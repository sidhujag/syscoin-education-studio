"use strict";

(() => {
  const $ = id => document.getElementById(id);
  const validId = id => typeof id === "string" && /^[0-9a-f]{32}$/.test(id);
  const params = new URLSearchParams(location.search);
  const edits = new Map(), fields = ["handle", "intro", "voice", "status"];
  const line = text => text.replace(/[ \t]*[\n\r\t\u2028\u2029]+[ \t]*/g, " ");
  const values = row => Object.fromEntries(fields.map(key => [key, (row[key] || "").trim()]));
  const same = (a, b) => fields.every(key => (a[key] || "").trim() === (b[key] || "").trim());
  const row = () => desk?.channels.find(item => item.channel === channel);
  const endpoint = () => view === "ideas" ? "/api/private/contributor-desk" : "/api/contributor-desk";
  const address = tab => "/contributors/?contributor=" + selected + "&view=" + tab;
  let selected = params.getAll("contributor").length > 1 ? "" : params.get("contributor");
  let view = params.get("view") === "ideas" ? "ideas" : "channels";
  let roster = [], profile, attribution, desk, channel, busy = false, sequence = 0;
  let note, expires = 0, timer;

  function publicBio(plan) {
    const base = profile.intro || "For " + (profile.audience || "your audience").replace(/\.$/, "") + ".";
    const normalized = name => name.normalize("NFKC").trim().replace(/\s+/g, " ").toLowerCase();
    const credit = normalized(profile.name) === normalized(attribution) ? attribution : profile.name + " · " + attribution;
    return credit + ". " + (plan.intro?.trim() || base) + (profile.ticker ? " · $SYS" : "");
  }

  // A check belongs to the actual handle and visible bio, including the
  // contributor's default intro. Changing only writer guidance leaves it intact.
  function needsPlan(current, local) {
    return current.status === "ready" && (values(current).handle !== values(local).handle ||
      current.bio !== publicBio(local));
  }

  function element(tag, text) {
    const el = document.createElement(tag);
    el.textContent = text;
    return el;
  }

  async function request(path, body) {
    const controller = new AbortController(), timeout = setTimeout(() => controller.abort(), 12000);
    try {
      const response = await fetch(path, {
        method: body ? "POST" : "GET", cache: "no-store", credentials: "same-origin",
        signal: controller.signal, redirect: "error",
        ...(body ? { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {}),
      });
      const data = await response.json().catch(() => null);
      if (!response.ok || !data || data.error) {
        const error = new Error(data?.error || "Studio could not complete this request.");
        error.status = response.status;
        throw error;
      }
      return data;
    } finally { clearTimeout(timeout); }
  }

  function controls() {
    $("contributor").disabled = busy || !roster.length;
    $("reload").disabled = $("retry").disabled = busy;
    $("switcher").inert = busy;
    $("channel").disabled = $("setup-fields").disabled = busy;
    $("channel-list").inert = $("conflict").inert = busy;
    $("discard").disabled = $("body").disabled = busy;
    $("open").inert = $("done").inert = busy;
    $("add-note").disabled = busy || !note?.body.trim();
    $("save").disabled = busy || !edits.has(channel) || !$("conflict").hidden;
    $("unsaved").textContent = edits.size ? " · " + edits.size + " edited" : "";
  }

  function setBusy(value) {
    busy = value;
    controls();
  }

  function navigation() {
    profile = validId(selected) ? roster.find(person => person.id === selected) : null;
    $("contributor").replaceChildren(new Option("Choose a pen name…", ""),
      ...roster.map(person => new Option(person.name, person.id)));
    $("contributor").value = profile?.id || "";
    $("switcher").hidden = !profile;
    $("empty").hidden = Boolean(profile);
    if (!profile) {
      $("empty-title").textContent = selected !== null ? "Contributor unavailable" :
        roster.length ? "Choose a contributor" : "Start with a pen name";
      $("empty-help").textContent = roster.length ? "Select a saved pen name above or add a contributor." :
        "Save a contributor profile to plan channels and keep local editorial notes.";
      return;
    }
    $("profile").href = "/profiles/?contributor=" + selected;
    for (const tab of ["channels", "ideas"]) {
      const link = $("view-" + tab);
      link.href = address(tab);
      if (tab === view) link.setAttribute("aria-current", "page");
      else link.removeAttribute("aria-current");
    }
    history.replaceState(null, "", address(view));
  }

  function validResponse(data) {
    const channels = data.channels;
    if (data.contributor_id !== selected || data.name !== profile.name || data.version !== profile.version ||
        !Array.isArray(channels) || !channels.length || channels.length !== profile.channels.length ||
        new Set(channels.map(c => c.channel)).size !== channels.length ||
        !channels.every(c => profile.channels.includes(c.channel) && ["planned", "ready"].includes(c.status) &&
          Number.isInteger(c.version) && c.version >= 0 && typeof c.label === "string" && typeof c.bio === "string" &&
          ["handle", "intro", "voice"].every(key => typeof (c[key] ?? "") === "string"))) return false;
    if (view === "channels") return true;
    return Array.isArray(data.ideas) && data.ideas.every(i => validId(i.id) && typeof i.body === "string" &&
      ["open", "done"].includes(i.status) && Number.isInteger(i.version) && Number.isFinite(i.created_at)) &&
      new Set(data.ideas.map(i => i.id)).size === data.ideas.length &&
      data.open_count === data.ideas.filter(i => i.status === "open").length;
  }

  // Private responses are only held while this contributor's Ideas view is open.
  function clearIdeas(forgetDraft) {
    $("ideas-view").hidden = true;
    $("open").replaceChildren();
    $("done").replaceChildren();
    $("done-group").hidden = $("no-ideas").hidden = true;
    $("body").value = "";
    $("body-count").textContent = $("idea-heading").textContent = $("expiry").textContent = "";
    $("done-heading").textContent = $("open-count").textContent = $("note-error").textContent = "";
    $("columns").removeAttribute("href");
    if (forgetDraft) {
      note = null;
      clearTimeout(timer);
      expires = 0;
      $("done-group").open = false;
    }
  }

  function problem(status, detail) {
    desk = null;
    const locked = view === "ideas" && (status === 403 || status === 401);
    clearIdeas(locked);
    $("channels-view").hidden = $("loading").hidden = $("empty").hidden = $("retired").hidden = true;
    $("feedback").textContent = "";
    $("unlock").hidden = !locked;
    $("problem-title").textContent = locked ? "Owner access required" : "Couldn’t open this desk";
    $("reason").textContent = locked ?
      "Unlock owner access in the new tab, then return here and choose Retry to see private notes." :
      detail || "Check that Studio is running and try again.";
    $("problem").hidden = false;
    setBusy(false);
  }

  function checkExpiry() {
    clearTimeout(timer);
    if (!expires || view !== "ideas") return false;
    const remaining = expires * 1000 - Date.now();
    if (remaining <= 0) {
      sequence++;
      problem(403);
      return true;
    }
    timer = setTimeout(checkExpiry, Math.min(remaining, 2147483647));
    return false;
  }

  function show(data) {
    if (!validResponse(data)) throw new Error("Mismatched desk.");
    $("problem").hidden = $("loading").hidden = true;
    if (view === "ideas") {
      if (data.expires_at != null) {
        if (!Number.isFinite(data.expires_at)) throw new Error("Invalid owner access.");
        expires = data.expires_at;
      }
      if (checkExpiry()) return;
      desk = data;
      renderIdeas();
    } else {
      desk = { version: data.version, channels: data.channels };
      if (!row()) channel = desk.channels[0].channel;
      for (const current of desk.channels) {
        const draft = edits.get(current.channel);
        if (draft && same(draft.local, current)) edits.delete(current.channel);
      }
      renderChannel();
    }
    controls();
  }

  async function load(message = "") {
    const serial = ++sequence;
    desk = null;
    setBusy(true);
    $("problem").hidden = $("empty").hidden = $("channels-view").hidden = $("retired").hidden = true;
    clearIdeas(view !== "ideas");
    $("feedback").textContent = "";
    $("loading").hidden = false;
    $("loading").textContent = view === "ideas" && selected ? "Checking owner access…" : "Loading contributor desk…";
    try {
      const data = await request("/api/profiles");
      if (serial !== sequence) return;
      const people = data.contributors || [];
      if (!people.every(person => validId(person.id) && typeof person.name === "string" &&
          Number.isInteger(person.version) && Array.isArray(person.channels)) ||
          new Set(people.map(person => person.id)).size !== people.length || !data.attribution) throw new Error();
      roster = people;
      attribution = data.attribution;
      $("credit").textContent = attribution;
      navigation();
      if (!profile) {
        clearIdeas(true);
        return;
      }
      const result = await request(endpoint() + "?contributor=" + selected);
      if (serial !== sequence) return;
      $("feedback").textContent = message;
      show(result);
    } catch (error) {
      if (serial === sequence) problem(error.status);
    } finally {
      if (serial === sequence) {
        $("loading").hidden = true;
        setBusy(false);
      }
    }
  }

  function switchTo(id, tab) {
    $("contributor").value = profile?.id || "";
    if (busy || (id === selected && tab === view)) return;
    if ((note?.body.trim() || (id !== selected && edits.size)) &&
        !confirm("Discard unsaved work before leaving this contributor or private view?")) return;
    if (id !== selected) {
      edits.clear();
      channel = null;
    }
    clearIdeas(true);
    selected = id;
    view = tab;
    navigation();
    if (!profile) history.replaceState(null, "", "/contributors/?view=" + view);
    load();
  }

  function receipt(data, action) {
    if (!validResponse(data)) return false;
    if (action.action === "channel") {
      const saved = data.channels.find(c => c.channel === action.channel);
      return saved?.version === action.version + 1 && same(action, saved);
    }
    const saved = data.ideas.find(item => item.id === action.id);
    if (action.action === "note") return saved?.body === action.body;
    return saved?.version === action.version + 1 && saved.status === action.status;
  }

  async function save(action) {
    if (busy || !desk || checkExpiry()) return;
    const serial = ++sequence, version = desk.version;
    const recheck = action.action === "channel" && needsPlan(row(), action);
    setBusy(true);
    $("feedback").textContent = $("setup-error").textContent = $("note-error").textContent = "";
    try {
      const result = await request(endpoint(), { ...action, contributor_id: selected, contributor_version: desk.version });
      if (serial !== sequence) return;
      if (!receipt(result, action)) throw new Error("Unconfirmed save.");
      show(result);
      if (serial !== sequence) return;
      if (view === "channels") $("save-status").textContent = recheck ?
        "Saved as planned. Check the new details before marking it ready." : "Channel saved.";
      else $("feedback").textContent = action.action === "note" ? "Note saved in Studio." :
        action.status === "done" ? "Marked done." : "Idea reopened.";
    } catch (error) {
      if (serial !== sequence) return;
      if (error.status === 409) {
        await load("The saved desk changed. Review the latest version before trying again.");
        if (action.action === "channel" && desk?.version === version && row()?.channel === action.channel &&
            row().version === action.version && edits.has(channel)) {
          // A duplicate checked handle is also a 409, with no newer plan to merge.
          $("feedback").textContent = "";
          if (action.status === "ready") {
            const draft = edits.get(channel);
            draft.local.status = "planned";
            if (same(draft.local, row())) edits.delete(channel);
            renderChannel();
          }
          $("setup-error").textContent = error.message;
        }
      } else if (error.status === 400) {
        $(view === "channels" ? "setup-error" : "note-error").textContent = error.message;
      } else {
        problem(error.status, "Studio couldn’t confirm the save. Choose Retry to check the saved version first.");
      }
    } finally {
      if (serial === sequence) setBusy(false);
    }
  }

  function count(key, max) {
    const length = [...$(key).value].length;
    $(key + "-count").textContent = length + " / " + max;
    $(key + "-count").classList.toggle("invalid", length > max);
  }

  function chooseChannel(key) {
    if (busy || key === channel || !desk?.channels.some(c => c.channel === key)) return;
    channel = key;
    renderChannel();
    $("channel-list").querySelector('[aria-pressed="true"]')?.focus({ preventScroll: true });
  }

  function drawList() {
    const choices = [], options = [];
    for (const current of desk.channels) {
      const edited = edits.has(current.channel);
      const status = edited ? "Unsaved" : current.status === "ready" ? "Checked by you" : "Planned";
      const button = element("button", "");
      button.type = "button";
      button.className = "choice";
      button.dataset.channel = current.channel;
      button.dataset.status = edited ? "edited" : current.status;
      button.setAttribute("aria-pressed", String(channel === current.channel));
      button.append(element("strong", current.label), element("small", status));
      button.onclick = () => chooseChannel(current.channel);
      choices.push(button);
      options.push(new Option(current.label + " · " + status, current.channel));
    }
    $("channel-list").replaceChildren(...choices);
    $("channel").replaceChildren(...options);
    $("channel").value = channel;
    $("progress").textContent = desk.channels.filter(c => c.status === "ready" &&
      edits.get(c.channel)?.local.status !== "planned").length + " of " +
      desk.channels.length + " ready";
  }

  function removedChannels() {
    // A profile edit can disable a channel while the owner is writing its plan.
    const container = $("retired");
    container.replaceChildren();
    for (const [key, draft] of edits) {
      if (desk.channels.some(current => current.channel === key)) continue;
      const details = document.createElement("details");
      const discard = element("button", "Discard these edits");
      discard.type = "button";
      discard.className = "secondary";
      discard.onclick = () => {
        if (busy || !confirm("Discard your unsaved changes to " + draft.base.label + "?")) return;
        edits.delete(key);
        removedChannels();
        controls();
      };
      details.append(element("summary", draft.base.label + " was removed from this profile. View unsaved edits"),
        element("p", "Re-enable the channel and refresh this desk to recover these edits."),
        element("p", fields.map(field => draft.local[field]).filter(Boolean).join("\n")), discard);
      container.append(details);
    }
    container.hidden = !container.childElementCount;
  }

  function previewChannel() {
    const current = row(), draft = edits.get(channel);
    const changed = current.version !== draft?.base.version || desk.version !== draft?.profileVersion;
    const stale = Boolean(draft && changed);
    $("setup-state").textContent = stale ? "Review edits" : draft ? "Unsaved" :
      current.status === "ready" ? "Checked by you" : "Planned";
    $("setup-state").dataset.status = draft ? "edited" : current.status;
    $("conflict").hidden = !stale;
    $("discard").hidden = !draft || stale;
    if (stale) {
      $("conflict-reason").textContent = "The profile or channel changed. Keep only your edited fields or use the saved plan.";
      $("latest").replaceChildren();
      const saved = values(current);
      for (const [key, name] of [["handle", "Handle"], ["intro", "Channel intro"], ["voice", "Note to writer"], ["status", "Owner status"]]) {
        $("latest").append(element("dt", name), element("dd", saved[key] || "None"));
      }
    }
    const recheck = draft && needsPlan(current, draft.local);
    $("ready").disabled = Boolean(stale || recheck);
    $("ready").checked = !$("ready").disabled && (draft?.local || current).status === "ready";
    $("ready-help").textContent = stale ? "Review the latest plan before checking it." : recheck ?
      "The handle or bio changed. Save as planned first, then check the new details." :
      "This check stays in Studio. No account is connected.";
    $("save").textContent = recheck ? "Save as planned" : "Save channel";
    $("bio").textContent = draft ? publicBio(draft.local) : current.bio;
    $("bio-label").textContent = draft ? "Bio preview" : "Public bio";
    $("copy").hidden = Boolean(draft);
    $("copy-status").textContent = draft ? "Save the plan to copy the bio." : "";
    count("intro", 90);
    count("voice", 240);
    drawList();
    controls();
  }

  function renderChannel() {
    const current = row(), form = edits.get(channel)?.local || values(current);
    $("channels-view").hidden = false;
    removedChannels();
    $("channel-heading").textContent = current.label;
    $("intro").placeholder = profile.intro || "Use the profile intro";
    const brief = {
      developer: "Confirm the review venue and include a verifiable change, the credited byline and one question.",
      media: "Agree on the scope of the briefing and verify each claim before the owner shares it.",
      partnership: "Confirm the teaching goal and credited byline. Avoid claims of an existing partnership.",
    }[channel];
    $("setup-help").textContent = brief ? "Plan the brief here. You decide whether and where to share it." :
      "Plan the profile here. Set it up yourself on " + current.label + ".";
    $("ready-label").textContent = brief ? "I reviewed this brief" : "I checked the public profile";
    $("owner-step").textContent = brief || "Set the handle and credited bio on " + current.label + ". Check how they appear on the public profile.";
    $("outreach").href = "/outreach/?contributor=" + selected;
    $("save-status").textContent = $("setup-error").textContent = "";
    for (const key of ["handle", "intro", "voice"]) $(key).value = form[key];
    previewChannel();
  }

  $("setup-fields").oninput = event => {
    const target = event.target;
    if (target.id === "intro" && line(target.value) !== target.value) {
      const caret = line(target.value.slice(0, target.selectionStart)).length;
      target.value = line(target.value);
      target.setSelectionRange(caret, caret);
    }
    const local = { handle: $("handle").value, intro: $("intro").value, voice: $("voice").value,
      status: $("ready").checked ? "ready" : "planned" };
    const draft = edits.get(channel) || { base: row(), profileVersion: desk.version };
    const prior = draft.local || row();
    if (needsPlan(row(), local) || values(local).handle !== values(prior).handle || publicBio(local) !== publicBio(prior)) {
      local.status = "planned";
    }
    if (same(local, row())) edits.delete(channel);
    else edits.set(channel, { ...draft, local, bio: publicBio(local) });
    $("setup-error").textContent = $("save-status").textContent = "";
    previewChannel();
  };

  $("setup").onsubmit = event => {
    event.preventDefault();
    if ($("save").disabled) return;
    const draft = values(edits.get(channel).local);
    const message = !/^[A-Za-z0-9_.-]{0,48}$/.test(draft.handle) ?
      "Use up to 48 letters, digits, underscores, dots or hyphens without the @." :
      [...draft.intro].length > 90 ? "Shorten the intro to 90 characters." :
      [...draft.voice].length > 240 ? "Shorten the writer note to 240 characters." : "";
    if (message) {
      $("setup-error").textContent = message;
      return;
    }
    save({ action: "channel", channel, version: row().version, ...draft });
  };

  $("keep").onclick = () => {
    const current = row(), draft = edits.get(channel), local = values(current);
    for (const key of fields) {
      if (values(draft.base)[key] !== values(draft.local)[key]) local[key] = draft.local[key];
    }
    const bio = publicBio(local);
    if (needsPlan(current, local) || (current.status !== "ready" &&
        (draft.bio !== bio || values(draft.local).handle !== values(local).handle))) local.status = "planned";
    if (same(local, current)) edits.delete(channel);
    else edits.set(channel, { base: current, profileVersion: desk.version, local, bio });
    renderChannel();
    $("save-status").textContent = "Review the plan before saving.";
  };

  $("accept").onclick = $("discard").onclick = () => {
    if (!confirm("Discard your unsaved changes to this channel?")) return;
    edits.delete(channel);
    renderChannel();
  };

  $("copy").onclick = async () => {
    if (!desk || view !== "channels" || edits.has(channel)) return;
    const current = row();
    try {
      await navigator.clipboard.writeText(current.bio);
      if (current === row() && !edits.has(channel)) $("copy-status").textContent = "Bio copied.";
    } catch {
      if (current !== row() || edits.has(channel)) return;
      getSelection()?.selectAllChildren($("bio"));
      $("copy-status").textContent = "Bio selected. Use Copy on your device.";
    }
  };

  function renderIdeas() {
    if (note?.id && desk.ideas.some(i => i.id === note.id && i.body === note.body.trim())) {
      note = null;
      $("feedback").textContent = "Note saved in Studio.";
    }
    $("idea-heading").textContent = "Ideas for " + profile.name;
    $("ideas-view").hidden = false;
    $("body").value = note?.body || "";
    $("columns").href = "/columns/?contributor=" + selected;
    $("expiry").textContent = expires ? "Owner access ends " + new Date(expires * 1000).toLocaleString(undefined,
      { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }) + ". Save before it expires." : "";
    count("body", 1200);
    $("open").replaceChildren();
    $("done").replaceChildren();
    for (const idea of desk.ideas) {
      const done = idea.status === "done";
      const card = document.createElement("article"), head = document.createElement("div");
      const stamp = new Date(idea.created_at * 1000);
      const date = element("time", stamp.toLocaleString(undefined,
        { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }));
      const button = element("button", done ? "Reopen" : "Mark done");
      card.className = "entry";
      head.className = "entry-head";
      date.dateTime = stamp.toISOString();
      button.className = "secondary";
      button.type = "button";
      button.onclick = () => save({ action: "mark", id: idea.id, version: idea.version, status: done ? "open" : "done" });
      head.append(date, button);
      card.append(head, element("p", idea.body));
      $(idea.status).append(card);
    }
    $("open-count").textContent = String(desk.open_count);
    $("no-ideas").hidden = desk.open_count > 0;
    const doneCount = $("done").childElementCount;
    $("done-group").hidden = !doneCount;
    $("done-heading").textContent = "Recently done · " + doneCount;
  }

  $("body").oninput = () => {
    if (checkExpiry()) return;
    const body = $("body").value;
    if (note?.body.trim() !== body.trim()) note = { body };
    else note.body = body;
    count("body", 1200);
    $("feedback").textContent = $("note-error").textContent = "";
    controls();
  };

  $("compose-idea").onsubmit = event => {
    event.preventDefault();
    if ($("add-note").disabled) return;
    const body = note.body.trim();
    if ([...body].length > 1200) {
      $("note-error").textContent = "Shorten the note to 1,200 characters.";
      return;
    }
    note.id ||= crypto.randomUUID().replaceAll("-", "");
    save({ action: "note", id: note.id, body });
  };

  $("contributor").onchange = event => switchTo(event.target.value || null, view);
  $("channel").onchange = event => chooseChannel(event.target.value);
  for (const tab of ["channels", "ideas"]) {
    $("view-" + tab).onclick = event => {
      if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      switchTo(selected, tab);
    };
  }
  $("reload").onclick = $("retry").onclick = () => { if (!busy && !checkExpiry()) load(); };
  window.addEventListener("beforeunload", event => {
    if (edits.size || note?.body.trim()) {
      event.preventDefault();
      event.returnValue = "";
    }
  });
  window.addEventListener("pagehide", () => {
    if (view === "ideas") {
      sequence++;
      desk = null;
      clearIdeas(true);
    }
  });
  window.addEventListener("pageshow", event => { if (event.persisted) load(); });
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && !checkExpiry() && !busy && desk) load();
  });
  load();
})();
