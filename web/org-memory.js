"use strict";

(() => {
  const mounted = new WeakMap();
  const sectors = {engineering: "Engineering", marketing: "Marketing", community: "Community", developers: "Developers"};
  const scopes = {all: "All notes", personal: "Personal", team: "Manager’s team", sector: "Sector", shared: "Everyone"};
  const kinds = {note: "Note", lesson: "Lesson", core: "Pinned preference"};
  const standupSource = "Approved for standup";
  const manages = member => member?.rank === "manager" || member?.rank === "coordinator";
  const takesTeamNotes = member => member.sector !== "community" || member.rank !== "staff";

  function element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }
  function button(label, className, run) {
    const node = element("button", className, label);
    node.type = "button";
    node.onclick = run;
    return node;
  }
  function field(text, control) {
    const label = element("label", "sm-field");
    control.setAttribute("aria-label", text);
    label.append(element("span", null, text), control);
    return label;
  }
  function textField(name, length, multiline = false) {
    const node = element(multiline ? "textarea" : "input");
    node.dataset.field = name;
    node.autocomplete = "off";
    node.spellcheck = false;
    node.maxLength = length;
    if (multiline) node.rows = 5;
    return node;
  }
  function chooser(values) {
    const node = element("select");
    node.autocomplete = "off";
    for (const [value, label] of Object.entries(values)) node.add(new Option(label, value));
    return node;
  }
  function status() {
    const node = element("p", "sm-status");
    node.setAttribute("role", "status");
    return node;
  }
  function tell(node, text, warn = false) {
    node.textContent = text;
    node.classList.toggle("sm-warning", warn);
  }

  function mount(host, {request, act, select}) {
    mounted.get(host)?.destroy();
    let closed = false, initial = true, pending = false, serial = 0, timer = 0;
    let rosterKey = "", members = new Map(), children = new Map(), bySector = new Map();
    let clock = 0, audienceChanged = false, standupOnly = false;
    const root = element("section", "org-memory");
    root.setAttribute("aria-label", "Memory library");
    const header = element("div", "sm-header");
    const add = button("Add note", "sm-primary", () => edit(true));
    add.disabled = true;
    header.append(element("h2", "sm-heading", "Memory library"), add);
    const privacy = element("p", "sm-privacy",
      "Only you can browse the whole library. Matching notes can go to Codex during work. Never add secrets.");
    const standupGuide = element("p", "sm-muted sm-standup-guide");
    standupGuide.hidden = true;
    standupGuide.append(button("Find standup lessons", "sm-link", () => {
      browsing.set("personal", "coordinator");
      standupOnly = true;
      query.value = standupSource;
      load();
      query.focus();
    }), "To approve one, add a personal lesson for Aster Venn.");
    const summary = status();
    host.replaceChildren(root);

    function managerOf(id) {
      const member = members.get(id);
      if (!member) return "";
      const lead = manages(member) ? member : members.get(member.parent_id);
      return manages(lead) && lead.sector === member.sector ? lead.id : "";
    }
    function readers(scope, key) {
      if (scope === "shared") return [...members.values()].filter(takesTeamNotes);
      if (scope === "sector") return (bySector.get(key) || []).filter(takesTeamNotes);
      const member = members.get(key);
      if (!member) return [];
      if (scope === "personal") return [member];
      if (scope !== "team" || !manages(member)) return [];
      // Sharing follows reporting lines only while they stay in the manager’s sector.
      const result = [member], seen = new Set([key]);
      for (const manager of result) {
        for (const child of children.get(manager.id) || []) {
          if (child.sector !== member.sector || seen.has(child.id)) continue;
          seen.add(child.id);
          result.push(child);
        }
      }
      return result.filter(takesTeamNotes);
    }
    function describe(scope, key) {
      const member = members.get(key);
      if (scope === "shared") return "everyone in the organization";
      if (scope === "sector") return sectors[key] || "Inactive sector";
      if (scope === "team") return member ? member.name + "’s team" : "Inactive team";
      return member?.name || "Inactive member";
    }
    function audience(scope, key, sector) {
      const local = scope === "personal" || scope === "team";
      const people = local && sector && members.get(key)?.sector !== sector ? [] : readers(scope, key);
      const details = element("details", "sm-audience");
      const count = people.length + (people.length === 1 ? " member" : " members");
      const audienceName = describe(scope, key);
      const label = !people.length ? "You only · " + audienceName :
        "You and " + audienceName + (scope === "personal" ? "" : " · " + count);
      details.append(element("summary", null, label));
      details.ontoggle = () => {
        if (closed || !details.isConnected || !details.open || details.childElementCount > 1) return;
        const names = element("div", "sm-readers");
        const rule = {
          shared: "Active members can use this note. Simulated readers stay separate.",
          sector: "Active members in this sector can use this note. Simulated readers stay separate.",
          team: "The manager and their reports in the same sector can use this note. Simulated readers stay separate.",
          personal: "Only this member can use the note in their work.",
        }[scope];
        details.append(element("p", "sm-muted", people.length ? rule : "No active member has access."), names);
        let shown = 0;
        const more = button("Show more names", "sm-link", reveal);
        function reveal() {
          more.remove();
          const batch = people.slice(shown, shown + 16);
          for (const person of batch) {
            const link = button(person.name, "sm-person", () => {
              if (!closed && members.has(person.id)) select(person.id);
            });
            link.title = "Open " + person.name + " in the organization";
            names.append(link);
          }
          shown += batch.length;
          if (shown < people.length) names.append(more);
        }
        reveal();
      };
      return details;
    }

    // The editor and browser have independent targets. Browsing never reassigns a draft.
    function targeting(writing, change) {
      const {all, ...destinations} = scopes;
      const scope = chooser(writing ? destinations : scopes), target = chooser({});
      const scopeField = field(writing ? "Share with" : "Scope", scope);
      const targetField = field("Member", target);
      const caption = targetField.firstChild;
      let context = "", key = "";
      function render() {
        const value = scope.value;
        targetField.hidden = value === "all" || value === "shared";
        if (targetField.hidden) return;
        const sector = value === "sector", team = value === "team";
        caption.textContent = sector ? "Sector" : team ? "Manager" : "Member";
        target.setAttribute("aria-label", caption.textContent);
        const options = [new Option("Choose a " + caption.textContent.toLowerCase(), "")];
        if (sector) {
          for (const [id, label] of Object.entries(sectors)) {
            if (bySector.has(id)) options.push(new Option(label, id));
          }
        } else {
          for (const person of members.values()) {
            if (team && !manages(person)) continue;
            options.push(new Option(person.name + (person.role ? " · " + person.role : ""), person.id));
          }
        }
        target.replaceChildren(...options);
        target.value = key;
        if (target.selectedIndex < 0) target.selectedIndex = 0;
      }
      function set(value, id) {
        scope.value = value;
        context = id || "";
        key = value === "personal" ? context : value === "team" ? managerOf(context) :
          value === "sector" ? members.get(context)?.sector || "" : "";
        render();
      }
      function read() {
        const value = scope.value;
        const member = value === "sector" ? (members.get(context)?.sector === key ? context :
          bySector.get(key)?.[0].id) : key;
        const valid = value === "all" || value === "shared" || Boolean(target.value && target.value === key && member);
        return {scope: value, key, id: member || "", context, valid};
      }
      scope.onchange = () => { set(scope.value, context); change(); };
      target.onchange = () => {
        key = target.value;
        context = scope.value === "sector" ? bySector.get(key)?.[0].id || "" : key;
        change();
      };
      return {scopeField, targetField, set, render, read};
    }

    const editor = element("form", "sm-editor");
    editor.hidden = true;
    editor.autocomplete = "off";
    editor.setAttribute("aria-label", "New memory");
    const fields = element("fieldset"), type = chooser(kinds);
    const writing = targeting(true, () => {
      audienceChanged = false;
      showAudience();
    });
    const destination = element("div", "sm-destination");
    const choices = element("div", "sm-choices");
    choices.append(writing.scopeField, writing.targetField, field("Kind", type));
    const title = textField("title", 125), body = textField("body", 2500, true), source = textField("source", 300);
    title.required = body.required = true;
    title.placeholder = "Give the note a short title";
    body.placeholder = "What should the editor remember?";
    source.placeholder = "A reference or context for this note";
    const count = element("span", "sm-count", "0 / 2500");
    count.setAttribute("aria-hidden", "true");
    const noteLabel = field("What to remember", body);
    noteLabel.firstChild.append(count);
    const sourceField = field("Source (optional)", source);
    const standup = element("div", "sm-standup");
    const approve = element("input");
    approve.type = "checkbox";
    const approvalLabel = element("label");
    approvalLabel.append(approve, "Approve for standup");
    const disclosure = element("p", "sm-muted",
      "If you opt in when joining Meet, Aster can use this lesson’s body. Up to 5 of the newest lessons, 1,400 characters total. No links or contact details.");
    disclosure.id = "sm-standup-info";
    approve.setAttribute("aria-describedby", disclosure.id);
    const replacingSource = element("p", "sm-warning", "Saving will replace your source with “Approved for standup”.");
    standup.append(approvalLabel, disclosure, replacingSource);
    standup.hidden = true;
    function canApprove(target) {
      const member = members.get(target.id);
      return target.valid && !audienceChanged && target.scope === "personal" && type.value === "lesson" &&
        target.id === "coordinator" && member?.rank === "coordinator" && member.sector === "studio";
    }
    function updateDraft() {
      count.textContent = approve.checked ? [...body.value.trim()].length + " / 1400" : body.value.length + " / 2500";
      discard.hidden = !dirty();
    }
    function syncApproval() {
      standup.hidden = !canApprove(writing.read());
      approve.disabled = standup.hidden;
      if (standup.hidden) approve.checked = false;
      sourceField.hidden = approve.checked;
      replacingSource.hidden = !approve.checked || !source.value.trim();
      updateDraft();
    }
    approve.onchange = syncApproval;
    approve.onkeydown = event => { if (event.key === "Enter") event.preventDefault(); };
    const draftStatus = status();
    const save = element("button", "sm-primary", "Save note");
    save.type = "submit";
    const controls = element("div", "sm-edit-actions");
    const discard = button("Discard", "sm-link", () => {
      if (pending || (dirty() && !window.confirm("Discard this unsaved note?"))) return;
      resetDraft(); edit(false);
    });
    controls.append(save, button("Close", "sm-secondary", () => edit(false)), discard);
    fields.append(choices, destination, field("Title", title), noteLabel, standup, sourceField,
      element("p", "sm-muted", "Unsaved drafts stay in this tab until you lock or leave."),
      draftStatus, controls);
    editor.append(fields);
    const dirty = () => Boolean(title.value || body.value || source.value || approve.checked);
    function showAudience() {
      syncApproval();
      const {scope, key, valid} = writing.read();
      destination.replaceChildren(element("strong", null, "Who can use this note"));
      if (valid) destination.append(audience(scope, key));
      else destination.append(element("p", "sm-warning", "Choose an active destination before saving."));
      if (valid && scope === "team" && type.value === "core" && ["community", "marketing"].includes(members.get(key)?.sector)) {
        destination.append(element("p", "sm-muted",
          "Studio keeps the latest pin from the closest team in work and Standup. Include the group’s preferences, source and date."));
      }
      if (audienceChanged && valid) {
        destination.append(element("p", "sm-warning", "The team changed while you were writing. Check who can use this note."),
          button("Confirm updated audience", "sm-secondary", () => { audienceChanged = false; showAudience(); }));
      }
      save.disabled = !valid || audienceChanged;
    }
    type.onchange = showAudience;
    function edit(open) {
      if (pending || closed) return;
      if (open && !dirty()) {
        const target = browsing.read();
        writing.set(target.scope === "all" ? "personal" : target.scope, target.valid ? target.context : "");
        showAudience();
      }
      add.hidden = open;
      editor.hidden = !open;
      add.textContent = dirty() ? "Resume draft" : "Add note";
      discard.hidden = !dirty();
      if (open) {
        tell(summary, "");
        (writing.read().valid ? title : writing.targetField.querySelector("select")).focus();
      } else add.focus({preventScroll: true});
    }
    function resetDraft() {
      title.value = body.value = source.value = "";
      type.value = "note";
      syncApproval();
      audienceChanged = false;
      tell(draftStatus, "");
    }
    editor.oninput = () => {
      updateDraft();
      tell(draftStatus, "");
    };
    editor.onsubmit = event => {
      event.preventDefault();
      const target = writing.read();
      if (pending || editor.hidden) return;
      if (approve.checked && (standup.hidden || !canApprove(target))) {
        approve.checked = false;
        showAudience();
        tell(draftStatus, "Check the audience and approval before saving.", true);
        return;
      }
      if (!target.valid || audienceChanged) return;
      if (!title.value.trim() || !body.value.trim()) {
        tell(draftStatus, "Add a title and something to remember.", true);
        (!title.value.trim() ? title : body).focus();
        return;
      }
      if (!approve.checked && source.value.trim() === standupSource) {
        tell(draftStatus, "Use the standup checkbox on a personal lesson for Aster Venn or choose a different source.", true);
        source.focus();
        return;
      }
      if (approve.checked && ([...body.value.trim()].length > 1400 || /@|:\/\/|\b(?:www\.|mailto:|tel:)|\b[\w-]+\.[a-z]{2,}\b/i.test(body.value))) {
        tell(draftStatus, "Use up to 1,400 characters without links or contact details for standup.", true);
        body.focus();
        return;
      }
      commit({action: "remember", scope: target.scope, member_id: target.id, kind: type.value,
        title: title.value.trim(), body: body.value.trim(), source: approve.checked ? standupSource : source.value.trim()});
    };

    const filters = element("form", "sm-filters");
    filters.autocomplete = "off";
    filters.setAttribute("role", "search");
    filters.setAttribute("aria-label", "Search memory");
    const browsing = targeting(false, () => { standupOnly = false; load(); });
    const query = textField("q", 100);
    query.type = "search";
    query.placeholder = "Topic, phrase or concept";
    const searchBox = element("div", "sm-query");
    const refresh = button("Refresh", "sm-secondary", () => load());
    searchBox.append(field("Search notes", query), refresh);
    filters.append(browsing.scopeField, browsing.targetField, searchBox);
    const resultStatus = status();
    resultStatus.classList.add("sm-results");
    resultStatus.setAttribute("aria-atomic", "true");
    const cards = element("div", "sm-cards");
    const empty = element("div", "sm-empty");
    empty.hidden = true;
    root.append(header, privacy, standupGuide, summary, editor, filters, resultStatus, empty, cards);
    function queueSearch(event) {
      standupOnly = false;
      // Invalidate old results immediately, including during an IME composition.
      clearTimeout(timer); serial++;
      refresh.disabled = false;
      cards.replaceChildren(); empty.hidden = true;
      tell(resultStatus, "Searching…");
      if (!event.isComposing) timer = setTimeout(load, 250);
    }
    query.oninput = query.oncompositionend = queueSearch;
    filters.onsubmit = event => { event.preventDefault(); load(); };

    function showResults(summary, info, searched) {
      if (!["hybrid", "building", "index"].includes(info?.mode)) return tell(resultStatus, summary);
      const {mode, indexed, total, used} = info;
      const matches = element("span", "sm-matches", summary);
      let message = "On-device search · Keywords and related ideas";
      if (mode !== "index") {
        message = mode === "building" ? "Preparing search by meaning on this device" : "Search by meaning is available on this device";
        if (searched && used === false) matches.append(" · Keywords and related ideas only");
        if (searched && used === true) {
          // A query can be processed before the first note is ready for comparison.
          message = indexed > 0 ? "Searched by meaning on this device" : "Checked the query’s meaning on this device";
        }
      }
      const label = element("span", "sm-search-mode", message);
      // Coverage is for the selected scope. The number of matches may be much smaller.
      if (mode !== "index" && Number.isSafeInteger(indexed) && Number.isSafeInteger(total) &&
          total > 0 && indexed >= 0 && indexed <= total) {
        const coverage = element("span", "sm-coverage");
        if (mode === "building") {
          const progress = element("progress");
          progress.max = total;
          progress.value = indexed;
          progress.setAttribute("aria-hidden", "true");
          coverage.append(progress);
        }
        coverage.append(indexed.toLocaleString() + " of " + total.toLocaleString() + (total === 1 ? " note ready" : " notes ready"));
        label.append(" ", coverage);
      }
      resultStatus.classList.remove("sm-warning");
      resultStatus.replaceChildren(matches, " ", label);
    }

    function detailsFor(note) {
      const scope = note.scope || (note.shared ? "shared" : note.group_id ? "team" : note.member_id ? "personal" : "sector");
      const key = {shared: "", personal: note.member_id, team: note.group_id, sector: note.sector}[scope];
      return {scope, key};
    }
    function card(note, searched, selected) {
      const {scope, key} = detailsFor(note);
      const entry = element("article", "sm-card");
      entry.dataset.noteId = note.id;
      const top = element("div", "sm-card-head");
      const badge = element("span", "sm-kind", kinds[note.kind]);
      badge.dataset.kind = note.kind;
      top.append(badge, element("span", "sm-scope", scopes[scope]));
      const approved = scope === "personal" && key === "coordinator" && note.sector === "studio" &&
        !note.group_id && !note.shared && note.kind === "lesson" && note.author === "Owner" && note.source === standupSource;
      if (approved) top.append(element("span", "sm-approved", standupSource + " · #" + note.id));
      entry.append(top, element("h3", null, note.title));
      if (selected) entry.append(element("p", "sm-reason", selected.has(note.id) ?
        "Included if you enable notes for Meet." : "Outside the current Meet limit."));
      const content = element("p", "sm-body", note.body);
      entry.append(content);
      if (note.body.length > 330 || note.body.split("\n").length > 6) {
        const expand = button("Read more", "sm-link", () => {
          const short = content.classList.toggle("sm-short");
          expand.setAttribute("aria-expanded", String(!short));
          expand.textContent = short ? "Read more" : "Show less";
        });
        expand.setAttribute("aria-expanded", "false");
        content.classList.add("sm-short");
        entry.append(expand);
      }
      if (searched && note.reason) entry.append(element("p", "sm-reason", note.reason));
      const meta = element("div", "sm-meta");
      const byline = element("p", null, note.author ? "By " + note.author : "Author unavailable");
      const date = new Date(Number(note.created_at) * 1000);
      if (!Number.isNaN(date.valueOf())) {
        const year = date.getFullYear() === new Date(clock * 1000).getFullYear() ? undefined : "numeric";
        const time = element("time", null, date.toLocaleString(undefined,
          {year, month: "short", day: "numeric", hour: "numeric", minute: "2-digit"}));
        time.dateTime = date.toISOString();
        byline.append(" · ", time);
      }
      meta.append(byline);
      if (!approved) meta.append(element("p", "sm-source", note.source ? "Source · " + note.source : "No source recorded"));
      entry.append(meta, audience(scope, key, note.sector));
      const confirm = element("div", "sm-confirm");
      const feedback = status();
      const withdraw = button("Withdraw", "sm-link", () => {
        if (pending || closed) return;
        confirm.hidden = false;
        withdraw.hidden = true;
        cancel.focus({preventScroll: true});
      });
      const cancel = button("Cancel", "sm-link", () => {
        if (pending) return;
        tell(feedback, "");
        confirm.hidden = true;
        withdraw.hidden = false;
        withdraw.focus({preventScroll: true});
      });
      const apply = button("Withdraw note", "sm-secondary", () => {
        if (confirm.hidden || !cards.contains(entry)) return;
        commit({action: "withdraw", note_id: note.id}, entry);
      });
      withdraw.dataset.withdraw = apply.dataset.withdraw = cancel.dataset.withdraw = "";
      withdraw.disabled = apply.disabled = cancel.disabled = pending;
      confirm.hidden = true;
      confirm.append(element("p", null, "Remove this note from future searches and work? The studio keeps its history."), apply, cancel, feedback);
      entry.append(withdraw, confirm);
      return entry;
    }

    async function load() {
      if (closed || initial) return;
      clearTimeout(timer);
      const stamp = ++serial, filter = browsing.read(), q = query.value.trim();
      cards.replaceChildren();
      empty.replaceChildren();
      empty.hidden = true;
      if (!filter.valid) {
        refresh.disabled = false;
        tell(resultStatus, "Choose an active " + (filter.scope === "team" ? "manager" :
          filter.scope === "sector" ? "sector" : "member") + " to browse notes.");
        return;
      }
      const params = new URLSearchParams({scope: filter.scope, q});
      if (filter.id) params.set("member_id", filter.id);
      const exact = standupOnly && q === standupSource && filter.scope === "personal" && filter.id === "coordinator";
      if (exact) params.set("standup", "1");
      refresh.disabled = true;
      tell(resultStatus, q ? "Searching…" : "Loading notes…");
      try {
        const data = await request("/organization/notes?" + params);
        if (closed || stamp !== serial) return;
        if (!Array.isArray(data?.items) || (exact && !Array.isArray(data.approved_ids))) throw Error();
        const selected = exact ? new Set(data.approved_ids) : null;
        const seen = new Set();
        const results = document.createDocumentFragment();
        for (const note of data.items) {
          if (seen.has(note.id)) continue;
          const {scope, key} = detailsFor(note);
          if (!Number.isSafeInteger(note.id) || note.id <= 0 || typeof note.body !== "string" ||
              typeof note.title !== "string" || !Object.hasOwn(kinds, note.kind) ||
              !Object.hasOwn(scopes, scope) || scope === "all") throw Error();
          if (filter.scope !== "all" && (filter.scope !== scope || filter.key !== key)) continue;
          seen.add(note.id);
          results.append(card(note, Boolean(q), selected));
        }
        if (selected && [...selected].some(id => !seen.has(id))) throw Error();
        cards.append(results);
        const count = seen.size;
        const context = filter.scope === "all" ? "All notes" : describe(filter.scope, filter.key);
        const summary = count + (count === 1 ? " note" : " notes") + " · " + context +
          (count >= 60 ? " · Showing up to 60. Narrow your search for more." : "");
        if (exact) {
          tell(resultStatus, selected.size + " selected for Meet when you opt in." +
            (data.more ? " Showing the first 60 approved lessons." : ""));
        } else showResults(summary, data.search, Boolean(q));
        if (!count) {
          empty.hidden = false;
          empty.append(element("p", null, q ? "No matching notes in this scope." : "No notes in this scope yet."));
          if (q) empty.append(button("Clear search", "sm-link", () => { query.value = ""; load(); query.focus(); }));
        }
      } catch {
        if (closed || stamp !== serial) return;
        tell(resultStatus, "Couldn’t load notes. Refresh to try again.", true);
      } finally {
        if (!closed && stamp === serial) refresh.disabled = false;
      }
    }
    function lockActions(locked) {
      pending = locked;
      fields.disabled = add.disabled = locked;
      for (const control of cards.querySelectorAll("[data-withdraw]")) control.disabled = locked;
    }
    async function commit(payload, entry) {
      if (closed || pending) return;
      lockActions(true);
      const saving = payload.action === "remember";
      const feedback = saving ? draftStatus : entry.querySelector(".sm-confirm .sm-status");
      tell(summary, "");
      tell(feedback, saving ? "Saving…" : "Withdrawing…");
      try {
        const result = await act(payload);
        if (closed) return;
        if (result === false || result?.ok === false || result?.error) throw Error(result?.error);
      } catch (err) {
        if (closed) return;
        lockActions(false);
        tell(feedback.isConnected ? feedback : summary,
          err?.message || "Couldn’t confirm the change. Check the library before retrying.", true);
        return;
      }
      lockActions(false);
      if (saving) {
        const target = writing.read();
        resetDraft();
        edit(false);
        tell(summary, "Note saved for " + describe(target.scope, target.key) + ".");
        if (query.value || browsing.read().scope !== "all") {
          summary.append(" ", button("Show notes there", "sm-link", () => {
            browsing.set(target.scope, target.id);
            query.value = ""; load();
          }));
        }
      } else {
        entry.remove();
        tell(summary, "Note withdrawn from future searches and work.");
      }
      // Once the write succeeds its form must stay retired, even during an outage.
      load();
    }
    function signature() {
      const target = writing.read();
      return JSON.stringify(readers(target.scope, target.key).map(p => p.id).sort());
    }
    function update(next, selectedId, now, reload = false) {
      if (closed) return;
      clock = Number(now) || Date.now() / 1000;
      const active = next.map(({id, parent_id, sector, rank, name, role, region}) =>
        ({id, parent_id, sector, rank, name, role, region}));
      const key = JSON.stringify(active);
      if (!initial && key === rosterKey) {
        // A Meet takeaway or withdrawal can change the notes without changing the roster.
        if (reload) return load();
        return;
      }
      rosterKey = key;
      const previous = !initial && dirty() ? signature() : null;
      members = new Map(active.map(person => [person.id, person]));
      standupGuide.hidden = members.get("coordinator")?.rank !== "coordinator";
      children = new Map();
      bySector = new Map();
      for (const member of active) {
        if (!children.has(member.parent_id)) children.set(member.parent_id, []);
        children.get(member.parent_id).push(member);
        if (!bySector.has(member.sector)) bySector.set(member.sector, []);
        bySector.get(member.sector).push(member);
      }
      if (initial) {
        initial = false;
        browsing.set(selectedId ? "personal" : "all", selectedId);
        add.disabled = false;
      } else {
        browsing.render();
        if (dirty() || !editor.hidden) {
          writing.render();
          if (previous !== null && previous !== signature()) audienceChanged = true;
          showAudience();
        }
      }
      load();
    }
    function protect(event) {
      if (!pending && !dirty()) return;
      event.preventDefault();
      event.returnValue = "";
    }
    function focusMember(id) {
      if (closed || initial || !id) return;
      browsing.set("personal", id);
      query.value = "";
      return load();
    }
    function destroy() {
      if (closed) return;
      closed = true; serial++;
      clearTimeout(timer);
      window.removeEventListener("beforeunload", protect);
      mounted.delete(host);
      query.value = "";
      resetDraft();
      cards.replaceChildren(); destination.replaceChildren();
      summary.replaceChildren(); resultStatus.replaceChildren();
      browsing.targetField.querySelector("select").replaceChildren();
      writing.targetField.querySelector("select").replaceChildren();
      children.clear(); members.clear(); bySector.clear();
      rosterKey = "";
      root.remove();
    }
    window.addEventListener("beforeunload", protect);
    const api = {update, focusMember, destroy};
    mounted.set(host, api);
    return api;
  }
  window.StudioMemory = Object.freeze({mount});
})();
