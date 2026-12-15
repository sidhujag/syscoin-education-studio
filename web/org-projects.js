"use strict";

(() => {
  const mounted = new WeakMap();
  const states = {blocked: "Blocked", active: "Active", proposed: "Proposed", paused: "Paused", done: "Done"};
  const priority = Object.keys(states);
  const valid = id => Number.isSafeInteger(id) && id > 0;
  function el(tag, cls, ...children) {
    const node = document.createElement(tag);
    if (cls) node.className = "sp-" + cls;
    node.append(...children);
    return node;
  }
  function button(text, run, cls = "link") {
    const node = el("button", cls, text);
    node.type = "button";
    node.onclick = run;
    return node;
  }
  function timestamp(seconds, now) {
    const date = new Date(seconds * 1000);
    if (!seconds || isNaN(date.valueOf())) return el("span");
    const parts = {month:"short", day:"numeric", year:date.getFullYear() === new Date().getFullYear() ? undefined : "numeric"};
    const stamp = date.toLocaleString(undefined, {...parts,hour:"numeric",minute:"2-digit"});
    const age = Math.floor((now - seconds) / 60);
    const value = !now ? stamp : age < 1 ? "Now" : age < 60 ? age+"m ago" : age < 1440 ?
      Math.floor(age/60)+"h ago" : date.toLocaleDateString(undefined,parts);
    const time = el("time", "time", value);
    time.title = stamp;
    time.dateTime = date.toISOString();
    return time;
  }

  function mount(host, {request, act, select, openWork}) {
    mounted.get(host)?.destroy();
    const root = el("section","shelf"), list = el("div","list"), message = el("div","notice");
    const heading = el("h3","heading"), drafts = new Map(), elsewhere = el("div","elsewhere");
    let team, members = new Map(), now, destroyed = false, extraSignature = "";
    root.setAttribute("aria-label","Team projects");
    message.setAttribute("role","status");
    const more = button("", () => {
      if (team.all && (team.cursors.length || team.status !== "all")) return browse([],"all",false);
      if (team.moveFailed) {
        message.replaceChildren();
        team.moveFailed = false;
      }
      team.all = !team.all;
      if (!team.all) for (const row of team.order.slice(2)) if (!row.state.body) row.node.open = false;
      visibility(team);
    });
    const filter = el("select","filter");
    filter.setAttribute("aria-label","Filter projects by status");
    filter.add(new Option("All statuses","all"));
    for (const status of priority) filter.add(new Option(states[status],status));
    filter.onchange = () => browse([],filter.value);
    const bar = el("div","bar",heading,more);
    const signals = el("div","signals");
    for (const status of ["blocked","active","proposed"]) {
      const link = button("",()=>browse([],status));
      link.dataset.status = status;
      signals.append(link);
    }
    const top = pagination(true), bottom = pagination(false);
    const tools = el("div","tools",filter,top.node);
    root.append(bar,signals,tools,message,list,bottom.node,elsewhere);
    host.replaceChildren(root);
    bar.hidden = signals.hidden = tools.hidden = bottom.node.hidden = true;

    function board(current,params) {
      const query = new URLSearchParams({manager_id:current.id,...params});
      return request("/organization/projects?"+query);
    }
    function browse(cursors,status=team.status,all=true) {
      return fetchProjects(team,{cursors,status,all});
    }
    function pagination(first) {
      const latest = button("Latest",()=>browse([]));
      const prev = button("Newer",()=>browse(team.cursors.slice(0,-1)));
      const next = button("Older",()=>browse([...team.cursors,team.next]));
      const label = el("span","number");
      const node = el("nav","pages",latest,prev,label,next);
      node.setAttribute("aria-label",first ? "Project pages" : "Project pages below the list");
      if (first) label.setAttribute("role","status");
      return {node,update(current,hide) {
        const depth = current.cursors.length;
        node.hidden = hide || (!depth && !valid(current.next));
        latest.hidden = depth < 2;
        latest.disabled = Boolean(current.moving);
        prev.disabled = !depth || current.moving;
        next.disabled = !valid(current.next) || current.moving;
        const text = current.moving ? "Loading…" : "Page "+(depth+1);
        if (label.textContent !== text) label.textContent = text;
      }};
    }

    function manager(id) {
      const member = members.get(id);
      return member?.rank === "manager" || member?.rank === "coordinator" ? member : null;
    }
    function person(id, name) {
      const label = members.get(id)?.name || name || "Former member";
      return members.has(id) ? button(label, () => {
        if (!destroyed && members.has(id)) select(id);
      }, "name") : document.createTextNode(label);
    }
    function evidence(record) {
      const version = valid(record.work_version) ? " · v"+record.work_version : "";
      const link = button((record.work_title || "Open work #"+record.work_id)+version+" ↗", () => {
        if (!destroyed && root.contains(link)) openWork(record.work_id);
      }, "work");
      const note = el("div","evidence",link);
      if (typeof record.work_ok === "boolean") {
        note.append(el("span",record.work_ok ? "pass" : "warn",record.work_ok ? "Check passed" : "Check failed"));
      }
      return note;
    }
    // Updates are immutable. Keep older entries only when the current page still
    // overlaps the previously loaded timeline, so no gap looks like a complete history.
    function syncHistory(row,project) {
      const last = project.updates.at(-1)?.id;
      const overlap = row.history?.findIndex(update=>update.id === last) ?? -1;
      if (overlap >= 0) {
        row.history = project.updates.concat(row.history.slice(overlap+1));
      } else {
        row.history = null;
        row.loading = false;
        row.historyError = "";
        row.before = project.next_update_before;
      }
    }
    async function loadEarlier(row) {
      const id = row.project.id, before = row.before;
      const live = () => !destroyed && team?.rows.get(id) === row && row.before === before;
      if (!live() || !valid(before) || row.loading) return;
      row.history ||= row.project.updates;
      row.loading = true;
      row.historyError = "";
      history(row);
      try {
        const data = await board(team,{project_id:id,before});
        if (!live()) return;
        const p = data?.items?.[0];
        if (p?.id !== id || p.manager_id !== row.state.manager || !p.updates?.length ||
            p.updates.some((update,i)=>!valid(update.id) || update.id >= (i ? p.updates[i-1].id : before)) ||
            (p.next_update_before != null && (!valid(p.next_update_before) || p.next_update_before >= before))) throw Error();
        const index = row.history.length;
        row.history = row.history.concat(p.updates);
        row.before = p.next_update_before;
        row.loading = false;
        row.expanded = true;
        const focus = row.node.open && (document.activeElement === document.body || row.progress.contains(document.activeElement));
        history(row);
        if (focus) focusEntry(row,index);
      } catch {
        if (!live()) return;
        row.loading = false;
        row.historyError = "Couldn’t load earlier updates.";
        history(row);
      }
    }
    function history(row) {
      const {project,progress} = row;
      const items = row.history || project.updates;
      const visible = row.expanded ? items : items.slice(0,3);
      const total = Math.max(items.length, project.update_count || 0);
      progress.replaceChildren();
      if (!items.length) return;
      const entries = el("ol","timeline");
      progress.append(el("h4","label",total > visible.length ? "Latest "+visible.length+" of "+total+" updates" : "Progress"),entries);
      for (const update of visible) {
        const action = update.reopened ? "Reopened" : update.kind === "reassign" ? "Reassigned" :
          update.kind === "create" ? "Created" : states[update.status];
        const meta = el("div","meta",person(update.member_id,update.name),timestamp(update.created_at));
        if (action) meta.append(el("span",null,action));
        const item = el("li","update",meta);
        if (update.body && !(update.kind === "create" && update.body === project.body) &&
            !(update === items[0] && update.body === project.blocker)) {
          item.append(el("p","body",update.body));
        }
        if (valid(update.work_id)) item.append(evidence(update));
        if (valid(update.reviewed_work_id)) {
          if (update.reviewed_work_id === update.work_id) meta.append(el("span",null,"Reviewed"));
          else item.append(evidence({work_id:update.reviewed_work_id, work_version:update.reviewed_work_version,
            work_title:"Reviewed work #"+update.reviewed_work_id}));
        }
        entries.append(item);
      }
      const nav = el("div","history-actions");
      if (visible.length < items.length) {
        const extra = items.length-visible.length;
        nav.append(button("Show "+extra+" earlier "+(extra===1?"update":"updates"),()=>{
          row.expanded = true;
          history(row);
          focusEntry(row,visible.length);
        }));
      } else if (valid(row.before)) {
        const earlier = button(row.loading ? "Loading updates…" : row.historyError ? "Retry earlier updates" :
          "Load earlier updates",()=>loadEarlier(row));
        earlier.disabled = Boolean(row.loading);
        nav.append(earlier);
      }
      if (row.expanded && visible.length > 3) nav.append(button("Show latest three",()=>{
        row.expanded = false;
        history(row);
        focusEntry(row,0);
      }));
      if (row.historyError && visible.length === items.length) {
        const error = el("p","warn",row.historyError);
        error.setAttribute("role","status");
        progress.append(error);
      }
      if (nav.childElementCount) progress.append(nav);
    }
    function focusEntry(row,index) {
      const item = row.progress.querySelector(".sp-timeline")?.children[index];
      if (!item) return;
      item.tabIndex=-1;
      item.focus({preventScroll:true});
      item.scrollIntoView({block:"nearest"});
    }
    function describe(row) {
      const p = row.project;
      const meta = el("div","meta",el("span",null,"#"+p.id));
      if (p.proposer_id || p.proposer_name) meta.append(el("span",null,"Proposed by ",person(p.proposer_id,p.proposer_name)));
      if (p.lead_id === p.manager_id) meta.append(el("span",null,"Manager & lead · ",person(p.manager_id,p.manager_name)));
      else {
        if (p.lead_id || p.lead_name) meta.append(el("span",null,"Lead · ",person(p.lead_id,p.lead_name)));
        meta.append(el("span",null,"Manager · ",person(p.manager_id,p.manager_name)));
      }
      meta.append(timestamp(p.created_at));
      row.description.replaceChildren(meta);
      if (p.body !== p.blocker) row.description.append(el("p","body",p.body));
      if (p.blocker) row.description.append(el("p","blocker","Blocked · "+p.blocker));
      if (valid(p.work_id) && !p.updates.slice(0,3).some(update=>update.work_id === p.work_id)) {
        row.description.append(evidence(p));
      }
      history(row);
    }

    function direction(row) {
      const {state, controls, project} = row;
      const prefix = "Project #"+project.id+"\n";
      const toggle = button("Give direction", () => {
        state.edit = !state.edit;
        show();
        if (state.edit) area.focus();
      });
      const area = el("textarea");
      area.rows = 3;
      area.maxLength = 1200 - prefix.length;
      area.value = state.body;
      area.autocomplete = "off";
      area.spellcheck = false;
      area.required = true;
      const submit = el("button","send","Queue direction");
      submit.type = "submit";
      const recipient = el("span");
      const form = el("form","form",
        el("label",null,recipient,area),
        el("p","hint","Project #"+project.id+" is included. Codex can read this during work."),
        submit);
      const feedback = el("p","notice");
      feedback.setAttribute("role","status");
      controls.append(toggle,form,feedback);
      function show() {
        const owner = manager(state.manager);
        if (owner) state.name = owner.name;
        recipient.textContent = "Internal direction to "+state.name;
        form.hidden = !state.edit;
        area.disabled = toggle.disabled = state.busy;
        submit.disabled = state.busy || !area.value.trim() || !owner || team?.stale;
        toggle.textContent = state.edit ? "Close direction" : state.body ? "Resume direction" : "Give direction";
        toggle.setAttribute("aria-expanded",String(Boolean(state.edit)));
        const notice = state.busy ? "Queueing…" : !owner ? "This manager is no longer active." : state.notice || "";
        if (feedback.textContent !== notice) feedback.textContent = notice;
        feedback.classList.toggle("sp-warn",Boolean(state.error));
        row.draft.hidden = !state.body;
      }
      area.oninput = () => {
        state.body = area.value;
        state.notice = "";
        state.error = false;
        show();
      };
      form.onsubmit = async event => {
        event.preventDefault();
        if (destroyed || !state.edit || state.busy || !area.value.trim() || team?.stale ||
            team?.rows.get(project.id)!==row || row.project.manager_id!==state.manager || !manager(state.manager)) return;
        state.busy = true;
        show();
        try {
          const reply = await act({action:"message",member_id:state.manager,body:prefix+area.value.trim()});
          if (destroyed) return;
          if (reply?.error || reply?.ok === false || reply === false) throw Error(reply?.error);
          state.edit = state.error = false;
          state.body = "";
          state.notice = "Direction queued for "+state.name+".";
        } catch (error) {
          if (destroyed) return;
          state.notice = error?.message || "Couldn’t confirm this message. Your draft is still here.";
          state.error = true;
        }
        state.busy = false;
        const current = team?.rows.get(project.id);
        if (current?.state === state) current.sync();
        otherDrafts();
      };
      row.sync = () => {
        if (area.value !== state.body) area.value = state.body;
        show();
      };
      show();
    }

    function create(project) {
      // A branch can include projects owned by a parent or a subordinate.
      // An unsent direction stays with the original manager, even after reassignment.
      const key = project.manager_id+"/"+project.id;
      const state = drafts.get(key) || {key, id:project.id, manager:project.manager_id, name:project.manager_name,
        title:project.title, body:""};
      drafts.set(key,state);
      const badge = el("span","badge"), title = el("span","title"), age = el("span","age");
      const draft = el("span","draft","Draft"), reason = el("span","reason");
      const description = el("div","description"), controls = el("div","controls"), progress = el("div","history");
      const node = el("details","project",
        el("summary","summary",badge,title,draft,age,reason),description,controls,progress);
      node.dataset.projectId = project.id;
      const row = {project,state,badge,title,age,draft,reason,node,description,controls,progress};
      node.ontoggle = () => {
        if (node.open && !destroyed && !description.childElementCount && root.contains(node)) describe(row);
      };
      direction(row);
      return row;
    }
    function visibility(current) {
      let hidden = 0;
      let blocked = 0;
      current.order.forEach((row,index) => {
        row.node.hidden = index >= 2 && !current.all && !row.node.open && !row.state.body &&
          !row.node.contains(document.activeElement);
        if (row.node.hidden) hidden++;
        else if (row.project.status==="blocked") blocked++;
      });
      more.hidden = !current.all && !hidden && !valid(current.next);
      more.disabled = Boolean(current.moving);
      more.textContent = current.all ? (current.cursors.length || current.status!=="all" ? "Summary" : "Show fewer") :
        current.moving ? "Loading…" : valid(current.next) ? "Browse all" : "Show "+hidden+" more";
      more.setAttribute("aria-expanded",String(Boolean(current.all)));
      signals.hidden = current.all || (!valid(current.next) && !(current.counts?.blocked > blocked));
      for (const link of signals.children) {
        const status = link.dataset.status;
        const count = current.counts?.[status];
        const text = count+" "+status;
        link.hidden = !count;
        link.disabled = Boolean(current.moving);
        if (link.textContent !== text) link.textContent = text;
      }
      tools.hidden = !current.all;
      filter.disabled = Boolean(current.moving);
      if (!current.moving) filter.value = current.status;
      top.update(current,!current.all);
      bottom.update(current,!current.all || current.order.length < 7);
    }
    function otherDrafts() {
      const extras = [...drafts.values()].filter(state => state.body && team?.rows.get(state.id)?.state!==state);
      const key = JSON.stringify([team?.id,extras.map(s=>[s.key,s.busy,s.notice,members.has(s.manager)])]);
      if (extraSignature === key) return;
      extraSignature = key;
      elsewhere.replaceChildren();
      for (const state of extras) {
        const copy = el("textarea");
        copy.value = state.body;
        copy.readOnly = true;
        copy.setAttribute("aria-label","Unsent direction for "+state.name);
        const details = el("details","saved",
          el("summary",null,(state.busy ? "Queueing for " : "Unsent direction for ")+state.name),
          el("p",null,"#"+state.id+" · "+state.title),copy);
        if (!state.busy) {
          if (manager(state.manager) && team?.id!==state.manager) details.append(button("Open team",()=>select(state.manager)));
          details.append(button("Discard draft",()=>{
            if (!confirm("Discard this unsent project direction?")) return;
            drafts.delete(state.key); otherDrafts();
          }));
        }
        elsewhere.append(details);
      }
    }
    function render(current, data, move) {
      if (!Array.isArray(data?.items)) throw Error();
      const {status,cursors} = move || current;
      if (data.next_before != null && (!valid(data.next_before) || data.next_before >= cursors.at(-1))) throw Error();
      const seen = new Map();
      for (const p of data.items) {
        if (!valid(p.id) || !p.manager_id || !Object.hasOwn(states,p.status) ||
            (status !== "all" && status !== p.status) ||
            typeof p.title !== "string" || typeof p.body !== "string" || !Array.isArray(p.updates) || seen.has(p.id)) {
          throw Error("Invalid project board.");
        }
        seen.set(p.id,p.manager_id);
      }
      if (move) {
        Object.assign(current,move);
        current.moveFailed = false;
      }
      current.next = data.next_before;
      current.counts = data.counts;
      for (const option of filter.options) {
        const status = option.value;
        const count = data.counts?.[status];
        const text = status === "all" ? "All statuses" : states[status]+(count==null ? "" : " · "+count);
        if (option.textContent !== text) option.textContent=text;
      }
      current.stale = false;
      for (const [id,row] of current.rows) {
        if (seen.get(id)===row.state.manager) continue;
        row.node.remove(); current.rows.delete(id);
        if (!row.state.body) drafts.delete(row.state.key);
      }
      const sorted = [...data.items].sort((a,b)=>priority.indexOf(a.status)-priority.indexOf(b.status) ||
        b.updated_at-a.updated_at || b.id-a.id);
      current.order = sorted.map(p=>{
        let row = current.rows.get(p.id);
        if (!row) { row=create(p); current.rows.set(p.id,row); }
        else row.sync();
        const updated = timestamp(p.updated_at || p.created_at,now);
        if (row.age.textContent !== updated.textContent || row.age.firstChild?.dateTime !== updated.dateTime) {
          row.age.replaceChildren(updated);
        }
        const signature = current.revision + JSON.stringify(p);
        if (signature !== row.signature) {
          row.signature = signature;
          row.project = p;
          row.title.textContent = p.title;
          row.badge.dataset.status = p.status;
          row.badge.textContent = states[p.status];
          row.reason.textContent = p.status==="blocked" ? p.blocker || "" : p.updates[0]?.reopened ? "Reopened" : "";
          syncHistory(row,p);
          if (row.node.open) describe(row);
          else {
            row.description.replaceChildren();
            row.progress.replaceChildren();
          }
        }
        return row;
      });
      // A new report may change ordering. Keep a focused editor in the same DOM position.
      if (list.contains(document.activeElement)) {
        for (const row of current.order) if (!list.contains(row.node)) list.append(row.node);
      } else {
        current.order.forEach((row,i)=>{
          if (list.children[i]!==row.node) list.insertBefore(row.node,list.children[i]||null);
        });
      }
      const count = current.order.length;
      const amount = Math.max(data.total || 0,count);
      const stamp = current.name+"/"+amount;
      if (current.stamp !== stamp) {
        current.stamp = stamp;
        heading.replaceChildren("Projects · ",person(current.id,current.name),el("span","count",String(amount)));
      }
      bar.hidden = !count && !current.all;
      const notice = count ? "" : cursors.length ? "No projects remain on this page. Check the latest projects." :
        status !== "all" ? "No projects match this status." : current.name+"’s team has no projects yet.";
      if (!current.moveFailed && message.textContent !== notice) message.textContent = notice;
      visibility(current);
      otherDrafts();
    }
    async function fetchProjects(current,move) {
      if (destroyed || team !== current || current.moving) return;
      const {status,cursors} = move || current;
      const sequence = ++current.sequence;
      const params = {};
      if (status !== "all") params.status=status;
      if (cursors.length) params.before=cursors.at(-1);
      if (move) {
        current.moving = true;
        visibility(current);
      }
      try {
        const payload = await board(current,params);
        if (destroyed || team !== current || sequence !== current.sequence) return;
        current.moving = false;
        render(current,payload,move);
        if (move && document.activeElement === document.body) {
          const dest = tools.hidden ? more : filter;
          dest.focus({preventScroll:true});
          bar.scrollIntoView({block:"nearest"});
        }
      } catch {
        if (!destroyed && team === current && sequence === current.sequence) {
          current.moving = false;
          current.moveFailed = Boolean(move);
          if (!move) current.stale = true;
          current.rows.forEach(row=>row.sync());
          visibility(current);
          message.replaceChildren(move ? "Couldn’t load that project page. " :
            current.rows.size ? "Couldn’t refresh these projects. " : "Couldn’t load projects for "+current.name+". ",
            button("Retry",()=>fetchProjects(current,move)));
          if (move) message.scrollIntoView({block:"nearest"});
        }
      }
    }
    function update(roster, selectedId, at) {
      if (destroyed) return;
      members = new Map(roster.map(member=>[member.id,member]));
      now = at || Date.now()/1000;
      if (now > 1e11) now /= 1000;
      const selected = members.get(selectedId);
      const lead = manager(selected?.rank==="staff" ? selected.parent_id : selectedId);
      if (team?.id!==lead?.id) {
        for (const [key,state] of drafts) if (!state.body) drafts.delete(key);
        team = lead ? {id:lead.id,name:lead.name,rows:new Map(),order:[],revision:0,sequence:0,cursors:[],status:"all"} : null;
        bar.hidden = signals.hidden = tools.hidden = bottom.node.hidden = true;
        heading.replaceChildren();
        list.replaceChildren();
        message.textContent = team ? "Loading team projects…" : "";
        otherDrafts();
      }
      if (!lead) return;
      team.name = lead.name;
      const names = JSON.stringify(roster.map(member=>[member.id,member.name,member.rank]));
      if (team.names !== names) {
        team.names = names;
        team.revision++;
        team.stale = true;
        team.rows.forEach(row=>row.sync());
      }
      return fetchProjects(team);
    }
    function protect(event) {
      if ([...drafts.values()].some(state=>state.body || state.busy)) {
        event.preventDefault(); event.returnValue = "";
      }
    }
    function destroy() {
      if (destroyed) return;
      destroyed = true;
      window.removeEventListener("beforeunload",protect);
      for (const input of root.querySelectorAll("textarea")) input.value = "";
      for (const block of [list,elsewhere,heading,message]) block.replaceChildren();
      root.replaceChildren(); root.remove();
      drafts.clear(); members.clear(); team = null;
      mounted.delete(host);
    }
    window.addEventListener("beforeunload",protect);
    const api = {update,destroy};
    mounted.set(host,api);
    return api;
  }
  window.StudioProjects = Object.freeze({mount});
})();
