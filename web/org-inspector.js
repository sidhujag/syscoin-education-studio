"use strict";

(() => {
  const mounted = new WeakMap();
  const sectors = { studio: "Studio", community: "Community", marketing: "Marketing",
    engineering: "Engineering", developers: "Developers" };
  const ranks = { coordinator: "Coordinator", manager: "Manager", staff: "Staff" };
  const channels = { email: "Email", x: "X", reddit: "Reddit" };
  const accountStates = { connected: "Connected", setup: "Not set up", waiting: "Waiting",
    attention: "Needs attention", offline: "Offline" };
  const meetLink = /^https:\/\/meet\.google\.com\/[a-z]{3}-[a-z]{4}-[a-z]{3}$/;
  const icons = {
    message: "M5 4h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2h-9l-5 3v-3a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2Z M8 9h8M8 13h5",
    down: "m6 9 6 6 6-6", up: "M6 18 18 6M7 6h11v11", close: "m6 6 12 12M6 18 18 6",
    add: "M12 5v14M5 12h14", review: "M5 4h14v16H5z M8 9h8M8 13h5",
    retire: "M4 8h15l-4-4m5 12H5l4 4", arrow: "M4 12h16m-6-6 6 6-6 6",
  };
  const icon = name => {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    const path = document.createElementNS(svg.namespaceURI, "path");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    path.setAttribute("d", icons[name]);
    svg.append(path);
    return svg;
  };
  function el(tag, style, ...children) {
    const node = document.createElement(tag);
    if (style) node.className = "si-" + style;
    node.append(...children);
    return node;
  }
  function text(node, value) {
    if (node.textContent !== value) node.textContent = value;
  }
  function button(style, label, click) {
    const node = el("button", style, label);
    node.type = "button";
    node.onclick = click;
    return node;
  }
  function compactTime(seconds, now) {
    if (!seconds) return "";
    const elapsed = Math.max(0, now - seconds);
    if (elapsed < 60) return "Now";
    if (elapsed < 3600) return Math.floor(elapsed / 60) + "m ago";
    if (elapsed < 86400) return Math.floor(elapsed / 3600) + "h ago";
    if (elapsed < 604800) return Math.floor(elapsed / 86400) + "d ago";
    return new Date(seconds * 1000).toLocaleDateString(undefined, { month: "short", day: "numeric" });
  }
  const stamp = (seconds, options) => new Date(seconds * 1000).toLocaleString(undefined, {
    month: "short", day: "numeric", hour: "numeric", minute: "2-digit", ...options,
  });
  // org_agenda.STOPPED marks a reader with no scheduled return.
  const stoppedAt = 253402300799;
  function cadence(minutes) {
    if (minutes === 0) return "One time";
    if (!Number.isSafeInteger(minutes) || minutes < 1) return "";
    for (const [period, name, once] of [[10080, "weeks", "Weekly"], [1440, "days", "Daily"], [60, "hours", "Hourly"]]) {
      if (minutes === period) return once;
      if (minutes % period === 0) return "Every " + minutes / period + " " + name;
    }
    return minutes === 1 ? "Every minute" : "Every " + minutes + " minutes";
  }
  const modelName = model => model === "gpt-6.3-astra" ? "GPT-6.3 Astra" : model || "";
  const readable = word => (word || "").replaceAll("_", " ").replace(/^./, c => c.toUpperCase());
  const effortName = value => value === "xhigh" ? "Extra high" : readable(value);
  const length = value => [...value.trim()].length;
  const hasText = draft => Boolean(draft && (draft.body?.trim() || draft.name?.trim() || draft.role?.trim() ||
    draft.region?.trim() || draft.rank === "manager" || draft.replace));
  const dirty = state => Object.values(state.drafts).some(hasText);
  const secureLink = source => {
    try {
      const url = new URL(source.url);
      if (url.protocol !== "https:" || url.username || url.password) return null;
      const a = el("a", "source", source.title || url.hostname, icon("up"));
      a.href = url.href;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      return a;
    } catch { return null; }
  };

  function mount(host, { request, act, select, memory, openWork, message }) {
    mounted.get(host)?.destroy();
    const root = el("section");
    root.className = "si";
    root.setAttribute("aria-label", "Selected team member");
    host.replaceChildren(root);
    const states = new Map();
    let active, roster = new Map(), reports = new Map(), now, destroyed = false;
    const current = p => !destroyed && active === p;
    const team = id => reports.get(id) || [];
    const manager = p => roster.get(p.person.parent_id);
    const coordinator = p => p.person.rank === "coordinator";
    const mustReplace = p => p.person.rank === "manager" && p.person.sector !== "studio" &&
      (p.person.parent_id === "coordinator" || manager(p)?.rank === "coordinator");

    function memberButton(id) {
      const member = roster.get(id);
      const link = button("member", member.name, () => {
        if (!destroyed && roster.has(id)) select(id);
      });
      link.append(icon("up"));
      return link;
    }

    function create(person) {
      const id = person.id;
      if (!states.has(id)) states.set(id, { name: person.name, drafts: {}, mode: "", notice: "", error: "", busy: false });
      const p = { id, person, state: states.get(id), rows: new Map(), fetch: 0 };
      root.dataset.sector = person.sector;
      const item = (tag, key) => p[key] = el(tag, key);
      const labels = el("div", "row", item("span", "rank"), item("span", "status"));
      const identity = el("div", "identity", item("span", "initials"),
        el("div", "title", item("h2", "name"), item("p", "role")));
      p.initials.setAttribute("aria-hidden", "true");
      p.message = button("message", "Message", () => message ? message(p.id) :
        mode(p, p.state.mode === "message" ? "" : "message"));
      p.message.prepend(icon("message"));
      p.manage = button("manage", "", () => {
        const next = coordinator(p) ? "add" : "manage";
        mode(p, p.state.mode === next ? "" : next);
      });
      const actions = el("div", "actions", p.message, p.manage);
      const contact = item("div", "contact");
      p.copy = button("link", "Copy email", event => copyEmail(p, event));
      contact.append(item("bdi", "email"), p.copy, item("span", "copied"));
      p.copied.setAttribute("role", "status");
      const inbox = item("details", "inbox");
      inbox.classList.add("si-insights");
      p.check = button("link", "Check inbox", event => checkInbox(p, event));
      p.check.hidden = true;
      const checked = item("p", "checked");
      checked.setAttribute("role", "status");
      inbox.append(el("summary", "", "Inbox & accounts", item("span", "unread"), icon("down")),
        item("ul", "accounts"), el("div", "row", el("h3", "", "Private notifications"), p.check),
        checked, item("div", "notifications"));
      contact.hidden = inbox.hidden = true;
      const head = el("header", "head", labels, identity, item("div", "report"), contact, actions,
        item("div", "tray"), item("p", "notice"), inbox);
      p.notice.setAttribute("role", "status");
      const plans = item("details", "plans");
      plans.append(el("summary", "", "Plans", item("span", "next"), icon("down")), item("ol", "agenda"));
      p.agenda.setAttribute("aria-label", "Personal reminders");
      plans.hidden = true;
      const style = item("details", "style");
      const changes = item("details", "changes");
      changes.append(el("summary", "", "What changed", icon("down")), item("ol", "revisions"));
      style.append(el("summary", "", item("span", "approach"), item("span", "habits"), icon("down")),
        changes, item("dl", "traits"));
      const reasoning = item("details", "reasoning");
      const forecast = item("div", "forecast");
      forecast.append(item("strong", "model"), item("p", "criteria"));
      reasoning.append(el("summary", "", "Reasoning", item("span", "estimate"), icon("down")),
        forecast, historyGroup(p, "turns", "Recorded turns"), historyGroup(p, "milestones", "Milestones"));
      reasoning.hidden = true;
      const outlook = item("div", "outlook");
      p.readOutlook = button("link", "", () => {
        p.expanded = !p.expanded;
        showOutlook(p, p.fullOutlook);
      });
      outlook.append(el("strong", "", "Evolving outlook"), item("p", "perspective"), p.readOutlook);
      outlook.hidden = true;
      const focus = el("section", "section", el("h3", "", "Current focus"), item("p", "focus"), item("p", "counts"),
        outlook, el("div", "insights", plans, style, reasoning));
      p.retry = button("link", "Retry", () => fetchMember(p));
      const issue = item("div", "issue");
      issue.setAttribute("role", "status");
      issue.append("Details unavailable.", p.retry);
      issue.hidden = true;
      const notes = button("link", "All notes", () => { if (current(p)) memory(id); });
      notes.append(icon("arrow"));
      const recall = item("details", "recall");
      recall.classList.add("si-insights");
      recall.append(el("summary", "", "What came to mind", item("span", "recalled"), icon("down")),
        item("p", "when"), item("ol", "memories"));
      recall.hidden = true;
      const learning = el("section", "section", el("div", "row", el("h3", "", "What they learned"), notes),
        item("p", "learning"), recall);
      p.more = button("link", "", () => { p.all = !p.all; showRows(p); });
      const activity = el("section", "section", el("h3", "", "Recent activity"), item("div", "feed"), item("p", "empty"), p.more);
      p.more.hidden = true;
      p.style.hidden = true;
      p.empty.textContent = "Loading activity…";
      p.focus.textContent = "Loading focus…";
      p.learning.textContent = "Loading notes…";
      root.replaceChildren(head, issue, focus, learning, activity, item("div", "other"));
      return p;
    }

    function status(p) {
      const person = p.person;
      const state = person.working ? "Working" : person.attention ? "For review" : person.pending ? "Queued" : "Idle";
      p.status.dataset.state = state;
      text(p.status, state);
      const info = [];
      if (person.attention) info.push(person.attention + " for review");
      if (person.pending) info.push(person.pending + " queued");
      if (person.last_at) info.push("Last active " + compactTime(person.last_at, now).toLowerCase());
      else if (!person.working) info.push("No completed work yet");
      text(p.counts, info.join(" · "));
      for (const row of p.rows.values()) text(row.time, compactTime(row.at, now));
    }

    function identity(p) {
      const person = p.person, parent = manager(p);
      root.dataset.sector = person.sector;
      const initials = person.name.trim().split(/\s+/).slice(0, 2).map(word => [...word][0]).join("");
      if (window.StudioPortrait) {
        if (!p.initials.firstChild) p.initials.append(window.StudioPortrait.create(person.id, 48));
      } else text(p.initials, initials.toUpperCase());
      text(p.rank, person.rank === "coordinator" ? "Studio coordinator" :
        (sectors[person.sector] || "Studio") + " · " + ranks[person.rank]);
      text(p.name, person.name);
      text(p.role, person.role);
      p.report.replaceChildren();
      if (parent) p.report.append("Reports to ", memberButton(parent.id));
      else if (person.rank === "coordinator") p.report.append("Reports to you");
      else p.report.append("Manager unavailable");
      const count = team(person.id).length;
      if (count) p.report.append(el("span", "reports", count + (count === 1 ? " report" : " reports")));
      if (coordinator(p)) p.manage.replaceChildren(icon("add"), "Add report");
      else p.manage.replaceChildren("Manage", icon("down"));
      status(p);
    }

    function workButton(p, id, description, style) {
      if (typeof openWork !== "function" || !Number.isSafeInteger(id) || id < 1) return null;
      const work = button(style, "Open work", () => {
        if (current(p) && root.contains(work)) openWork(id);
      });
      work.append(icon("arrow"));
      work.title = "Open work #" + id;
      work.setAttribute("aria-description", description);
      return work;
    }

    function eventRow(p, event) {
      const time = el("time");
      if (event.created_at) time.title = stamp(event.created_at);
      const summary = el("summary", "", el("span", "event-title", (event.simulated ? "Simulation · " : "") + (event.title || "Activity")), time, icon("down"));
      const body = el("div", "event-detail", el("p", "", event.body || ""));
      const peer = event.member_id === p.id ? event.peer_id : event.member_id;
      if (peer && peer !== p.id && roster.has(peer)) body.append(memberButton(peer));
      for (const source of event.sources || []) {
        const link = secureLink(source);
        if (link) body.append(link);
      }
      const details = el("details", "event", summary, body);
      const node = el("div", "entry", details);
      // Keep the work shortcut outside the disclosure so each control is a
      // separate tap target, including while the full activity is collapsed.
      const work = workButton(p, event.work_id, summary.firstChild.textContent, "work");
      if (work) node.append(work);
      return { node, details, time, at: event.created_at };
    }

    function showRows(p) {
      const rows = [...p.rows.values()];
      for (const [i, row] of rows.entries()) row.node.hidden = !p.all && i >= 3 && !row.details.open;
      p.more.hidden = rows.length <= 3;
      text(p.more, p.all ? "Show fewer" : "Show all " + rows.length);
      p.empty.hidden = Boolean(rows.length);
      text(p.empty, "Activity will appear after the first update.");
    }

    function activity(p, events) {
      // Reuse unchanged disclosure elements so a poll does not close readings or move keyboard focus.
      const next = new Map();
      for (const event of events) {
        if (next.has(event.id)) continue;
        const peer = event.member_id === p.id ? event.peer_id : event.member_id;
        const key = JSON.stringify([event, roster.get(peer)?.name]);
        const prior = p.rows.get(event.id);
        const row = prior?.key === key ? prior : eventRow(p, event);
        if (prior && prior !== row) row.details.open = prior.details.open;
        row.key = key;
        const before = p.feed.children[next.size];
        if (row.node !== before) p.feed.insertBefore(row.node, before || null);
        next.set(event.id, row);
      }
      for (const [id, row] of p.rows) if (row !== next.get(id)) row.node.remove();
      p.rows = next;
      showRows(p);
    }

    function showOutlook(p, value) {
      p.fullOutlook = (value || "").trim();
      p.outlook.hidden = !p.fullOutlook;
      const letters = [...p.fullOutlook];
      const long = letters.length > 145;
      const excerpt = letters.slice(0, 140).join("").replace(/\s+\S{0,25}$/, "");
      text(p.perspective, long && !p.expanded ? excerpt + "…" : p.fullOutlook);
      p.readOutlook.hidden = !long;
      p.readOutlook.setAttribute("aria-expanded", String(Boolean(p.expanded)));
      text(p.readOutlook, p.expanded ? "Show less" : "Read full outlook");
    }

    function historyGroup(p, key, label) {
      const turns = key === "turns";
      const list = el("ol");
      const extra = el("details", "earlier");
      const count = el("span");
      const rest = el("ol");
      extra.append(el("summary", "", count, icon("down")), rest);
      const group = el("section", "history", el("h4", "", label), list, extra);
      let prior;
      p[key] = items => {
        const signature = JSON.stringify(items);
        if (signature === prior) return;
        prior = signature;
        group.hidden = !turns && !items.length;
        list.replaceChildren();
        rest.replaceChildren();
        if (turns && !items.length) list.append(el("li", "hint", "No recorded effort yet."));
        const limit = 2;
        const earlier = items.length - limit;
        extra.hidden = earlier <= 0;
        rest.start = limit + 1;
        text(count, extra.hidden ? "" : earlier + " earlier " + (earlier === 1 ? key.slice(0, -1) : key));
        for (const [index, item] of items.entries()) {
          const title = turns ? [effortName(item.effort), readable(item.status)].filter(Boolean).join(" · ") : item.title;
          const heading = el("div", "row", el("strong", "", title));
          if (item.at) heading.append(el("time", "", stamp(item.at)));
          const row = el("li", "", heading);
          if (turns && item.model) row.append(el("small", "", modelName(item.model)));
          const detail = turns ? item.reason : item.detail;
          if (detail) row.append(el("p", "", detail));
          const work = workButton(p, item.work_id, title, "link");
          if (work) row.append(work);
          (index < limit ? list : rest).append(row);
        }
      };
      return group;
    }

    function development(p, data) {
      const effort = effortName(data?.next_effort);
      const turns = Array.isArray(data?.turns) ? data.turns : [];
      const milestones = Array.isArray(data?.milestones) ? data.milestones : [];
      p.reasoning.hidden = !effort && !turns.length && !milestones.length;
      p.estimate.hidden = !effort;
      text(p.estimate, effort ? "Next estimate · " + effort : "");
      p.forecast.hidden = !effort;
      text(p.model, modelName(data?.model));
      text(p.criteria, data?.next_reason || "");
      p.turns(turns);
      p.milestones(milestones);
    }

    function showRecall(p, data) {
      const items = Array.isArray(data?.items) ? data.items.filter(item =>
        typeof item?.text === "string" && item.text.trim() && ["gist", "full"].includes(item.detail)) : [];
      const key = items.length ? JSON.stringify([data.at, items]) : "";
      if (p.recallKey === key) return;
      p.recallKey = key;
      p.memories.replaceChildren();
      p.recall.hidden = !items.length;
      if (!items.length) {
        p.recall.open = false;
        text(p.recalled, "");
        text(p.when, "");
        return;
      }
      text(p.recalled, items.length + (items.length === 1 ? " item" : " items"));
      text(p.when, "Last completed turn" + (data.at ? " · " + stamp(data.at) : ""));
      const kinds = { note: "Note", lesson: "Lesson", core: "Pinned preference", outlook: "Outlook" };
      const scopes = { personal: "Personal", team: "Team", shared: "Everyone", sector: "Sector" };
      for (const item of items) {
        const label = [scopes[item.scope], kinds[item.kind], item.detail === "gist" ? "Gist" : "Full text"];
        const uses = Number.isSafeInteger(item.uses) && item.uses > 0 ?
          item.uses + (item.uses === 1 ? " recall" : " recalls") : "";
        p.memories.append(el("li", "", el("strong", "", item.title),
          el("small", "", label.filter(Boolean).join(" · ")), el("p", "", item.text),
          el("small", "", [item.why, uses].filter(Boolean).join(" · "))));
      }
    }

    function checkIn(seconds, zone = false) {
      const sameYear = new Date(seconds * 1000).getFullYear() === new Date(now * 1000).getFullYear();
      return stamp(seconds, { year: sameYear ? undefined : "numeric", timeZoneName: zone ? "short" : undefined });
    }

    async function copyEmail(p, event) {
      if (!current(p) || !event.isTrusted || p.contact.hidden || root.closest("[hidden]")) return;
      const address = p.email.textContent;
      if (!address || p.copy.disabled) return;
      p.copy.disabled = true;
      let copied = false;
      try {
        await navigator.clipboard.writeText(address);
        copied = true;
      } catch { /* The address remains selectable if clipboard access is unavailable. */ }
      if (!current(p) || address !== p.email.textContent) return;
      p.copy.disabled = false;
      text(p.copied, copied ? "Email copied." : "Select the address to copy it.");
    }

    function clearInbox(p) {
      if (!p) return;
      p.inbox.hidden = p.contact.hidden = true;
      p.inbox.open = false;
      p.copy.disabled = false;
      p.check.hidden = true;
      text(p.checked, "");
      p.accounts.replaceChildren();
      p.notifications.replaceChildren();
      text(p.email, "");
      text(p.copied, "");
      text(p.unread, "");
      p.accountKey = p.mailKey = "";
    }

    async function checkInbox(p, event) {
      if (!event.isTrusted || !current(p) || !p.inbox.open || p.check.hidden ||
          p.state.checking || root.closest("[hidden]")) return;
      const address = p.email.textContent;
      p.state.checking = p.check.disabled = true;
      text(p.checked, "Checking email…");
      let checked = false;
      try {
        // The owner session posts this object as JSON. Never route a read
        // through the organization action handler, which refreshes every room.
        const reply = await request("/organization/inbox", { member_id: p.id });
        const inbox = reply?.inbox;
        if (current(p) && !p.check.hidden && p.email.textContent === address && !reply?.error &&
            Array.isArray(inbox?.accounts) && Array.isArray(inbox.items)) {
          showInbox(p, inbox);
          checked = inbox.accounts.some(entry => entry?.channel === "email" && entry.state === "connected");
        }
      } catch { /* Keep provider details out of the inspector. */ }
      if (current(p)) await fetchMember(p);
      p.state.checking = false;
      if (!destroyed && active?.state === p.state) active.check.disabled = false;
      if (current(p) && !p.check.hidden) {
        text(p.checked, checked ? "Inbox checked." : "Couldn’t confirm the check. Review email status and try again.");
      }
    }

    function notification(p, item) {
      const state = item.seen ? "Seen by member" : "Unread by member";
      const seen = el("span", item.seen ? "seen" : "unseen", state);
      const source = [channels[item.channel], item.at && checkIn(item.at)].filter(Boolean).join(" · ");
      const row = el("li", "", el("div", "row", el("small", "", source), seen));
      if (item.redacted) {
        if (item.url) row.append(el("strong", "", "Google Meet invitation"));
        else row.append(el("strong", "", "Redacted notification"), el("p", "", "Content withheld."));
      } else {
        row.append(el("strong", "", item.title || "Notification"));
        if (item.sender) row.append(el("small", "", "From ", el("bdi", "", item.sender)));
        if (item.text) row.append(el("p", "", item.text));
      }
      if (item.url) {
        const url = item.url;
        const open = button("link", "Open Google Meet", event => {
          if (event.isTrusted && current(p) && p.inbox.open && root.contains(open) && !root.closest("[hidden]")) {
            window.open(url, "_blank", "noopener,noreferrer");
          }
        });
        open.append(icon("up"));
        open.title = url;
        row.append(open);
      }
      return row;
    }

    function showInbox(p, data) {
      if (!Array.isArray(data?.accounts) || !Array.isArray(data.items)) return clearInbox(p);
      p.inbox.hidden = false;
      const unread = Number.isSafeInteger(data.unread) && data.unread >= 0 ? data.unread + " unread" : "";
      text(p.unread, unread);
      const accounts = Object.keys(channels).map(channel => {
        const account = data.accounts.find(entry => entry?.channel === channel);
        const state = Object.hasOwn(accountStates, account?.state) ? account.state : "unknown";
        return { channel, state, handle: account?.handle || "", detail: account?.detail || "", checked: account?.checked_at };
      });
      p.check.hidden = !accounts.some(entry => entry.channel === "email" &&
        ["connected", "attention", "offline"].includes(entry.state));
      p.check.disabled = Boolean(p.state.checking);
      if (p.check.hidden) text(p.checked, "");
      const key = JSON.stringify(accounts);
      if (key !== p.accountKey) {
        p.accountKey = key;
        p.accounts.replaceChildren();
        for (const {channel, state, handle, detail, checked} of accounts) {
          const chip = el("span", "connection", accountStates[state] || "Unknown");
          chip.dataset.state = state;
          const row = el("li", "", el("div", "row", el("strong", "", channels[channel]), chip));
          if (channel === "email") {
            const address = /^[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+$/.test(handle) ? handle : "";
            p.contact.hidden = !address;
            if (p.email.textContent !== address) {
              text(p.email, address);
              text(p.copied, "");
              p.copy.disabled = false;
            }
          } else if (handle) row.append(el("bdi", "", handle));
          if (detail) row.append(el("p", "", detail));
          if (checked) row.append(el("small", "", "Checked " + checkIn(checked)));
          p.accounts.append(row);
        }
      }
      // A redacted calendar invitation may expose only its direct Meet action.
      // An absent redaction flag never counts as permission.
      const items = data.items.filter(item => item && Object.hasOwn(channels, item.channel)).map(item => {
        const { id, channel, at, seen } = item;
        const redacted = item.redacted !== false && item.redacted !== 0;
        const invitation = !redacted || (item.redacted === true && item.calendar === true);
        const url = invitation && channel === "email" && typeof item.url === "string" && meetLink.test(item.url) ? item.url : "";
        const meta = { id, channel, at, seen, redacted, url };
        return redacted ? meta : { ...meta, sender: item.sender, title: item.title, text: item.text };
      });
      const mailKey = JSON.stringify(items);
      if (mailKey === p.mailKey) return;
      p.mailKey = mailKey;
      const more = el("details", "earlier");
      more.open = !!p.notifications.querySelector("details[open]");
      const recent = el("ol"), rest = el("ol");
      for (const [index, item] of items.entries()) (index < 2 ? recent : rest).append(notification(p, item));
      p.notifications.replaceChildren(items.length ? recent : el("p", "hint", "No recent notifications."));
      if (items.length > 2) {
        more.append(el("summary", "", "Earlier notifications (" + (items.length - 2) + ")", icon("down")), rest);
        p.notifications.append(more);
      }
    }

    function showPlans(p, agenda) {
      const plans = (Array.isArray(agenda) ? agenda : []).filter(plan =>
        plan?.title && Number.isFinite(plan.due_at) && plan.due_at > 0 && plan.due_at < stoppedAt)
        .sort((a, b) => a.due_at - b.due_at);
      const due = plan => typeof plan.due === "boolean" ? plan.due : plan.due_at <= now;
      const count = plans.filter(due).length;
      const key = JSON.stringify([plans, count]);
      if (key === p.planKey) return;
      p.planKey = key;
      p.plans.hidden = !plans.length;
      p.agenda.replaceChildren();
      if (!plans.length) {
        p.plans.open = false;
        text(p.next, "");
        return;
      }
      text(p.next, count ? count + " due" : "Next · " + checkIn(plans[0].due_at));
      for (const plan of plans) {
        const time = el("time", "", checkIn(plan.due_at, true));
        time.dateTime = new Date(plan.due_at * 1000).toISOString();
        const when = el("div", "schedule", time);
        const repeat = cadence(plan.repeat_minutes);
        if (repeat) when.append(" · " + repeat);
        const row = el("li", "", el("strong", "", plan.title), when);
        if (due(plan)) when.prepend(el("span", "due", "Due · "));
        p.agenda.append(row);
      }
    }

    function showStyle(p, data = {}) {
      const member = data.member || {};
      const active = Array.isArray(data.traits) ? data.traits : [];
      const changes = Array.isArray(data.changes) ? data.changes : [];
      const key = JSON.stringify([member.personality, member.interests, member.region, member.turns,
        member.next_at, active, changes]);
      if (p.styleKey === key) return;
      p.styleKey = key;
      p.traits.replaceChildren();
      p.revisions.replaceChildren();
      const trait = (name, value) => {
        if (value) p.traits.append(el("dt", "", name), el("dd", "", value));
      };
      const counts = [];
      const evolved = active.length || changes.length;
      trait(evolved ? "Starting approach" : "Approach", member.personality);
      trait(evolved ? "Starting interests" : "Interests", member.interests);
      for (const kind of ["habit", "interest"]) {
        const items = active.filter(item => item?.kind === kind && item.text);
        if (!items.length) continue;
        counts.push(items.length + " " + kind + (items.length === 1 ? "" : "s"));
        p.traits.append(el("dt", "", kind === "habit" ? "Current habits" : "New interests"));
        for (const item of items) {
          const why = el("small", "", item.why || "");
          if (item.at) why.append(" ", el("time", "", (item.why ? "· " : "") + stamp(item.at)));
          p.traits.append(el("dd", "trait", item.text, why));
        }
      }
      trait("Audience", member.region);
      trait("Completed turns", Number.isInteger(member.turns) ? String(member.turns) : "");
      trait("Next turn", member.next_at === stoppedAt ? "No scheduled turn" : member.next_at ? checkIn(member.next_at) : "");
      for (const change of changes) {
        if (!["add", "change", "drop"].includes(change?.action) || !["habit", "interest"].includes(change.kind)) continue;
        const action = { add: "Added", change: "Changed", drop: "Dropped" }[change.action];
        const label = action + (change.kind === "habit" ? " a habit" : " an interest");
        const heading = el("div", "row", el("strong", "", label));
        if (change.at) heading.append(el("time", "", stamp(change.at)));
        const row = el("li", "", heading, el("p", "", change.text || change.previous || ""));
        if (change.action === "change" && change.previous) row.append(el("small", "", "Previously · " + change.previous));
        if (change.why) row.append(el("small", "", change.why));
        p.revisions.append(row);
      }
      p.changes.hidden = !p.revisions.childElementCount;
      if (p.changes.hidden) p.changes.open = false;
      p.habits.hidden = !counts.length;
      text(p.habits, counts.join(" · "));
      text(p.approach, counts.length || !p.changes.hidden ? "How I work" : "Work style and interests");
      p.style.hidden = !p.traits.childElementCount && p.changes.hidden;
    }

    async function fetchMember(p) {
      if (!current(p)) return;
      const serial = ++p.fetch;
      p.retry.disabled = true;
      try {
        const data = await request("/organization/member?id=" + encodeURIComponent(p.id));
        if (!current(p) || serial !== p.fetch) return;
        if (data?.member?.id !== p.id || !Array.isArray(data.events) || !Array.isArray(data.notes)) throw new Error();
        const member = data.member, recent = data.notes[0];
        text(p.focus, member.focus || (p.person.working ? "Working on the current assignment." : "Waiting for the next assignment."));
        showOutlook(p, member.outlook);
        development(p, data.development);
        showRecall(p, data.recall);
        showInbox(p, member.active === false || member.active === 0 ? null : data.inbox);
        text(p.learning, recent?.body || recent?.title || "No notes recorded yet.");
        p.learning.dataset.empty = String(!recent);
        p.learning.title = recent?.title || "";
        showPlans(p, data.agenda);
        showStyle(p, data);
        activity(p, data.events);
        status(p);
        p.issue.hidden = true;
      } catch {
        if (!current(p) || serial !== p.fetch) return;
        p.issue.hidden = false;
        p.retry.disabled = false;
        p.style.hidden = p.more.hidden = true;
        showPlans(p, []);
        showStyle(p);
        p.rows.clear();
        p.feed.replaceChildren();
        p.focus.textContent = p.learning.textContent = "Unavailable";
        showOutlook(p, "");
        development(p, null);
        showRecall(p, null);
        clearInbox(p);
        p.learning.title = "";
        p.empty.hidden = false;
        p.empty.textContent = "Couldn’t load activity.";
      }
    }

    function addOptions(p) {
      let depth = 0, parent = p.person;
      while (parent?.parent_id && depth < 16) {
        depth++;
        parent = roster.get(parent.parent_id);
      }
      if (!parent || depth >= 16 || team(p.id).length >= 16 || roster.size >= 5000) return [];
      return depth === 15 ? ["staff"] : ["staff", "manager"];
    }

    function controls(p) {
      const state = p.state;
      const mode = state.mode;
      p.message.disabled = p.manage.disabled = state.busy || state.retired === true;
      p.message.dataset.draft = String(hasText(state.drafts.message));
      p.manage.dataset.draft = String(["review", "retire", "add"].some(key => hasText(state.drafts[key])));
      if (!message) p.message.setAttribute("aria-expanded", String(mode === "message"));
      p.manage.setAttribute("aria-expanded", String(Boolean(mode && mode !== "message")));
      p.tray.inert = state.busy;
      p.tray.hidden = !mode;
      text(p.notice, state.busy ? "Saving…" : state.error || state.notice);
      p.notice.dataset.error = String(Boolean(state.error));
    }

    // Only an explicit action may scroll. Keep the whole editor visible when
    // possible, and prioritize the focused field on short phone screens.
    function reveal(focus, group) {
      focus.focus({ preventScroll: true });
      const target = group && group.offsetHeight <= (window.visualViewport?.height || innerHeight) ? group : focus;
      target.scrollIntoView({ block: "nearest" });
    }

    function mode(p, next) {
      if (!current(p) || p.state.busy || p.state.retired) return;
      const trigger = p.state.mode === "message" ? p.message : p.manage;
      p.state.mode = next;
      p.state.error = p.state.notice = "";
      p.confirming = false;
      editor(p);
      if (!next) return reveal(trigger);
      const focus = p.tray.querySelector("textarea, select, .si-option") || p.tray.querySelector("button");
      if (focus) reveal(focus, p.tray);
    }

    function editor(p) {
      const state = p.state, parent = manager(p);
      if (coordinator(p) && !["message", "add"].includes(state.mode)) state.mode = "";
      if (p.person.rank === "staff" && state.mode === "add") state.mode = "";
      const kind = state.mode;
      p.tray.replaceChildren();
      controls(p);
      if (!kind) return;
      if (kind === "manage") {
        const options = [];
        if (parent) options.push(["review", "Ask manager to review"]);
        if (p.person.rank === "manager") options.push(["add", "Add direct report"]);
        options.push(["retire", mustReplace(p) ? "Replace member" : "Retire or replace"]);
        for (const [key, label] of options) {
          const choice = button("option", label, () => mode(p, key));
          choice.dataset.action = key;
          choice.dataset.draft = String(hasText(state.drafts[key]));
          choice.prepend(icon(key));
          p.tray.append(choice);
        }
        return;
      }
      const replace = mustReplace(p);
      const addRanks = addOptions(p);
      const draft = state.drafts[kind] ||= kind === "add" ?
        { rank: "staff", name: "", role: "", region: "" } : { body: "" };
      const title = { message: "Private message", review: "Request a review", add: "Add a direct report",
        retire: replace ? "Replace member" : "Retire or replace" }[kind];
      const close = button("close", "", () => { mode(p, ""); });
      close.setAttribute("aria-label", "Close editor");
      close.append(icon("close"));
      p.tray.append(el("div", "row", el("h3", "", title), close));
      if (kind === "add" && !addRanks.length && !hasText(draft)) {
        p.tray.append(el("p", "hint", "This team has reached its size or reporting limit. Choose another manager."));
        return;
      }
      if (kind === "review" && !parent) {
        p.tray.append(el("p", "hint", "No direct manager is available for review."));
        return;
      }
      const form = el("form", "form");
      form.autocomplete = "off";
      form.noValidate = true;
      const submit = el("button", "submit");
      submit.type = "submit";
      const discard = button("discard", "Discard", () => {
        if (hasText(draft) && !window.confirm("Discard this draft for " + p.person.name + "?")) return;
        delete state.drafts[kind];
        mode(p, "");
      });
      const footer = el("div", "form-actions", submit, discard);
      const hint = el("p", "hint");
      const counters = [];
      const replaceMember = () => replace || Boolean(draft.replace);
      const reason = () => replaceMember() ?
        "A new digital member takes this role and its team. Existing work stays with " + p.person.name + "." :
        team(p.id).length + team(p.person.parent_id).length - 1 > 16 ?
          "The parent team is full. Studio will add a replacement to keep direct reports together." :
        team(p.id).length ? "Direct reports move to " + (parent?.name || "the next manager") + ". Existing work is kept." :
          "This removes the member from the team. Existing work is kept.";
      function check() {
        let valid = kind === "add" ? addRanks.includes(draft.rank) : length(draft.body) > 0;
        for (const { key, max, counter } of counters) {
          const n = length(draft[key]);
          text(counter, n + " / " + max);
          counter.dataset.invalid = String(n > max);
          if (n > max) valid = false;
        }
        if (kind === "retire") text(hint, reason());
        submit.disabled = !valid || state.busy;
        discard.hidden = !hasText(draft);
        controls(p);
      }
      function field(key, label, input, max) {
        const counter = el("small");
        counter.setAttribute("aria-hidden", "true");
        if (max) counters.push({ key, max, counter });
        input.name = key;
        input.value = draft[key] || "";
        input.oninput = () => {
          draft[key] = input.value;
          state.notice = state.error = "";
          check();
        };
        form.append(el("label", "", el("span", "field-label", label, counter), input));
      }

      if (kind === "add") {
        hint.textContent = addRanks.length ? "Reports to " + p.person.name + ". Leave fields blank for Studio defaults." :
          "This team has reached its limit. You can keep or discard your draft.";
        form.append(hint);
        const rank = el("select");
        for (const key of addRanks) rank.add(new Option(ranks[key], key));
        if (!addRanks.includes(draft.rank)) rank.add(new Option(ranks[draft.rank] + " unavailable", draft.rank));
        field("rank", "Position", rank);
        for (const [key, label, max] of [["name", "Digital name", 60], ["role", "Role", 100], ["region", "Audience region", 80]]) {
          const input = el("input");
          input.type = "text";
          input.placeholder = key === "region" ? p.person.region || "Global" : "Optional";
          field(key, label, input, max);
        }
        submit.textContent = "Add report";
      } else {
        hint.textContent = kind === "review" ?
          (parent?.name || "Their manager") + " will review " + p.person.name + "’s work. This request leaves the role unchanged." :
          "Queue an instruction for " + p.person.name + ". It stays inside Studio.";
        form.append(hint);
        if (kind === "retire" && !replace) {
          const box = el("input");
          box.type = "checkbox";
          box.name = "replace";
          box.checked = Boolean(draft.replace);
          box.onchange = () => { draft.replace = box.checked; check(); };
          form.append(el("label", "checkbox", box, "Add a replacement"));
        }
        const body = el("textarea");
        body.rows = 3;
        body.required = true;
        const label = { message: "Instruction", review: "What should the manager review?", retire: "Reason for this change" };
        field("body", label[kind], body, kind === "retire" ? 250 : 1200);
        submit.textContent = { message: "Queue message", review: "Request review", retire: "Review change" }[kind];
      }
      form.append(footer);
      form.onsubmit = event => {
        event.preventDefault();
        if (!current(p) || !form.isConnected || submit.disabled || state.busy || p.state.mode !== kind) return;
        if (kind === "retire") {
          p.confirming = true;
          const replacing = replaceMember();
          const confirm = button("danger", replacing ? "Confirm replacement" : "Confirm retirement", () => {
            if (!p.confirming || !confirm.isConnected) return;
            p.confirming = false;
            perform(p, kind, { body: draft.body.trim(), replace: replacing });
          });
          const back = button("discard", "Go back", () => mode(p, kind));
          const question = (replacing ? "Replace " : "Retire ") + p.person.name + "?";
          form.replaceWith(el("div", "confirm", el("strong", "", question), el("p", "hint", reason() +
            " Unread messages will be archived. This cannot be undone."),
            el("p", "reason", draft.body.trim()), el("div", "form-actions", confirm, back)));
          reveal(back, p.tray);
          return;
        }
        perform(p, kind, kind === "add" ?
          { rank: draft.rank, name: draft.name.trim(), role: draft.role.trim(), region: draft.region.trim() } :
          { body: draft.body.trim() });
      };
      p.tray.append(form);
      check();
    }

    async function perform(p, kind, fields) {
      const state = p.state;
      if (!current(p) || state.busy || state.retired || state.mode !== kind) return;
      state.busy = true;
      state.error = "";
      controls(p);
      const id = p.id;
      let result;
      try {
        result = await act({ action: kind, member_id: id, ...fields });
        if (destroyed) return;
        if (result?.error) throw new Error(result.error);
        if (kind === "add" && !result?.member_id) throw new Error("Couldn’t confirm the new team member.");
        delete state.drafts[kind];
        state.mode = "";
        state.notice = { message: "Private message queued.", review: "Manager review requested.",
          add: "Direct report added.", retire: fields.replace ? "Replacement requested." : "Member retired." }[kind];
        if (kind === "retire") state.retired = true;
      } catch (error) {
        if (!destroyed) state.error = error?.message || "Couldn’t save this change. Your draft is still here.";
      } finally {
        state.busy = false;
        if (!destroyed && active?.state === state) editor(active);
        if (!destroyed && active) otherDrafts(active);
      }
      if (kind === "add" && !state.error && current(p) && result?.member_id) select(result.member_id);
    }

    function otherDrafts(p) {
      const other = [...states.entries()].find(([id, state]) => id !== p.id && !state.busy && dirty(state));
      p.other.hidden = !other;
      if (!other) {
        p.other.replaceChildren();
        delete p.other.dataset.member;
        return;
      }
      const [id, state] = other;
      const key = JSON.stringify([id, roster.get(id)?.name]);
      if (p.other.dataset.member === key) return;
      p.other.dataset.member = key;
      if (roster.has(id)) {
        p.other.replaceChildren("Unsaved draft for ", memberButton(id));
        return;
      }
      // A staffing change can remove the recipient while the owner is typing.
      // Keep the text recoverable in this tab and never redirect it to a successor.
      const details = el("details", "orphan", el("summary", "", "Drafts for former member " + state.name, icon("down")));
      const fields = Object.values(state.drafts).filter(hasText);
      const body = el("div", "");
      details.ontoggle = () => {
        body.replaceChildren();
        if (!details.open) return;
        for (const draft of fields) {
          const copy = el("textarea");
          copy.readOnly = true;
          copy.value = draft.body || [draft.rank, draft.name, draft.role, draft.region].filter(Boolean).join("\n");
          copy.setAttribute("aria-label", "Unsent draft for " + state.name);
          body.append(copy);
        }
        body.append(button("discard", "Discard drafts", () => {
          if (!window.confirm("Discard unsent drafts for " + state.name + "?")) return;
          states.delete(id);
          otherDrafts(p);
        }));
      };
      details.append(body);
      p.other.replaceChildren(details);
    }

    function update(members, selectedId, currentTime) {
      if (destroyed) return;
      now = currentTime || Date.now() / 1000;
      if (now > 1e11) now /= 1000;
      roster = new Map();
      reports = new Map();
      for (const member of members) {
        if (member.active === false || member.active === 0) continue;
        roster.set(member.id, member);
        if (!reports.has(member.parent_id)) reports.set(member.parent_id, []);
        team(member.parent_id).push(member.id);
      }
      const person = roster.get(selectedId);
      if (!person || active?.id !== selectedId) clearInbox(active);
      if (!person) {
        active = null;
        const other = el("div", "other");
        other.hidden = true;
        root.replaceChildren(el("p", "blank", roster.size ? "Select a member to see their work." : "No active members."), other);
        if (roster.size) otherDrafts({ id: null, other });
        return;
      }
      const changed = active?.id !== selectedId;
      if (changed) active = create(person);
      const p = active;
      p.person = person;
      const signature = JSON.stringify([person.parent_id, person.name, person.rank, person.role, person.region,
        manager(p)?.name, team(p.id).slice().sort(), team(person.parent_id).length, addOptions(p)]);
      if (changed || signature !== p.signature) {
        p.signature = signature;
        if (!changed && p.state.mode) p.state.notice = "The team changed. Review your draft before continuing.";
        p.confirming = false;
        identity(p);
        editor(p);
      } else status(p);
      otherDrafts(p);
      return fetchMember(p);
    }

    function warn(event) {
      if ([...states.values()].some(state => state.busy || dirty(state))) {
        event.preventDefault();
        event.returnValue = "";
      }
    }
    window.addEventListener("beforeunload", warn);
    const api = {
      update,
      destroy() {
        if (destroyed) return;
        destroyed = true;
        clearInbox(active);
        active = null;
        states.clear();
        roster.clear();
        reports.clear();
        window.removeEventListener("beforeunload", warn);
        mounted.delete(host);
        root.remove();
      },
    };
    mounted.set(host, api);
    return api;
  }

  window.StudioInspector = { mount };
})();
