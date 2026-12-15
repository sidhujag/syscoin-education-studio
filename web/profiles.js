"use strict";

(() => {
  const $ = id => document.getElementById(id);
  const limits = { name: [2, 42], series: [0, 55], audience: [3, 100], intro: [0, 90], voice: [10, 360] };
  const labels = { name: "Editorial name", series: "Series title", channels: "Channels", audience: "Audience",
    intro: "Public intro", ticker: "Include $SYS in the bio", voice: "Writing direction", learn: "Learn from approved drafts" };
  const records = new Map(), views = new Map();
  const params = new URLSearchParams(location.search);
  const contributorId = id => typeof id === "string" && /^[0-9a-f]{32}$/.test(id);
  const author = params.get("contributor"), channel = params.get("channel");
  let selected = author !== null ? (contributorId(author) || author === "new" ? author : "") :
    (contributorId(channel) || channel === "new" ? "" : channel);
  let feeds = [], starters = [], returnTo, attribution;
  let loading = false, saving = false;
  const active = () => records.get(selected);
  const keyOf = profile => profile.id || profile.channel;
  const isNew = profile => Boolean(profile?.id && profile.version === 0);
  const pendingId = () => [...records.values()].find(record => isNew(record.saved))?.saved.id;
  const channelLabel = id => feeds.find(feed => feed.channel === id)?.label || id;
  const recordFor = saved => {
    const { name, audience, voice, learn } = saved;
    const draft = { name, audience, voice, learn };
    if (saved.id) Object.assign(draft, { series: saved.series, channels: [...saved.channels],
      intro: saved.intro || "", ticker: saved.ticker === true });
    return { saved, draft };
  };
  const line = text => text.replace(/[ \t]*[\r\n\t\u2028\u2029]+[ \t]*/g, " ");
  const nameKey = name => name.normalize("NFKC").trim().replace(/\s+/g, " ").toLowerCase();
  const projectName = name => nameKey(name) === nameKey(attribution);
  function normalized(draft) {
    const clean = { ...draft, audience: line(draft.audience) };
    if ("intro" in draft) clean.intro = line(draft.intro);
    for (const key of Object.keys(limits)) if (key in clean) clean[key] = clean[key].trim();
    return clean;
  }
  const sameChannels = (a, b) => a.length === b.length && a.every(channel => b.includes(channel));
  const sameField = (a, b, key) => key === "channels" ? sameChannels(a.channels, b.channels) :
    key === "intro" ? (a.intro || "") === (b.intro || "") :
    key === "ticker" ? Boolean(a.ticker) === Boolean(b.ticker) : a[key] === b[key];
  const matches = (a, b) => Object.keys(a).every(key => sameField(a, b, key));
  const dirty = record => !matches(normalized(record.draft), record.saved);
  const unsaved = () => [...records.values()].filter(dirty);

  function complete(profile, byline) {
    if (!profile || !["name", "audience", "voice", "bio"].every(key => typeof profile[key] === "string") ||
        typeof profile.learn !== "boolean" || !Number.isInteger(profile.version) || !Array.isArray(profile.lessons)) return false;
    if (!byline) return !profile.id && typeof profile.channel === "string" && typeof profile.label === "string";
    return contributorId(profile.id) && profile.version > 0 && typeof profile.series === "string" &&
      (profile.intro === undefined || typeof profile.intro === "string") &&
      (profile.ticker === undefined || typeof profile.ticker === "boolean") &&
      Array.isArray(profile.channels) && profile.channels.length && new Set(profile.channels).size === profile.channels.length;
  }

  function node(tag, text) {
    const element = document.createElement(tag);
    if (text) element.textContent = text;
    return element;
  }

  const manage = node("a", "Manage channels and ideas →");
  manage.id = "manage-contributor";
  $("draft-status").append(node("br"), manage);

  async function request(payload) {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 12000);
    try {
      const response = await fetch(payload?.id ? "/api/contributors" : "/api/profiles", {
        method: payload ? "POST" : "GET", credentials: "same-origin", cache: "no-store",
        redirect: "error", signal: controller.signal,
        ...(payload ? { headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) } : {}),
      });
      const result = await response.json();
      if (!response.ok || result.error) {
        const error = new Error(result.error || "Studio could not complete the request.");
        error.status = response.status;
        throw error;
      }
      return result;
    } finally { clearTimeout(timeout); }
  }

  // Keep the same generated ID across retries, channel switches and refreshes.
  function newContributor() {
    const pending = pendingId();
    if (pending) return pending;
    const id = crypto.randomUUID().replaceAll("-", "");
    records.set(id, recordFor({ id, version: 0, name: "", audience: "", voice: "", series: "",
      channels: [], learn: false, approved: 0, lessons: [], bio: "", updated_at: null }));
    return id;
  }

  // A name collision also returns 409. If the version has not advanced, the
  // editor can correct the name in place without a version comparison.
  function resume(record) {
    if (record.rejection) record.error = record.rejection;
    record.rejection = "";
    record.conflict = false;
  }

  // Reconcile lost acknowledgements against the normalized values without losing later typing.
  function receive(profile) {
    const key = keyOf(profile), current = records.get(key);
    if (current && profile.version < (current.latest || current.saved).version) return;
    if (!current || !dirty(current) ||
        (profile.version > current.saved.version && matches(normalized(current.draft), profile))) {
      records.set(key, recordFor(profile));
    } else {
      if (current.unconfirmed) current.error = "";
      current.unconfirmed = false;
      if (current.unavailable) current.conflict = current.unavailable = false;
      if (current.saved.version !== profile.version) {
        current.conflict = true;
        current.latest = profile;
      } else {
        resume(current);
        current.saved = profile;
      }
    }
  }

  function controls() {
    const record = active();
    $("reload").disabled = saving || loading;
    $("fields").disabled = saving || !record;
    $("chooser").inert = saving;
    $("add-contributor").disabled = saving || loading || !feeds.length;
    $("add-contributor").hidden = isNew(record?.saved);
    $("add-contributor").querySelector("span").textContent = pendingId() ? "Resume contributor" : "Add contributor";
    $("save").textContent = saving ? "Saving…" : record?.saved.id ? "Save contributor" : "Save profile";
    $("save").disabled = saving || loading || !record || !dirty(record) || record.conflict || record.unconfirmed;
    $("starter").disabled = loading || saving || Boolean(record?.conflict || record?.unconfirmed);
    $("discard").disabled = saving;
    $("keep").disabled = $("accept").disabled = loading || saving;
  }

  async function refresh() {
    if (loading || saving) return;
    loading = true;
    controls();
    $("error").hidden = true;
    try {
      const result = await request(), contributors = result.contributors || [];
      if (typeof result.attribution !== "string" || !result.attribution.trim() ||
          !result.profiles?.length || !result.profiles.every(p => complete(p, false)) ||
          !contributors.every(p => complete(p, true))) throw new Error("Incomplete profiles.");
      feeds = result.profiles;
      starters = (result.starters || []).filter(item => typeof item.name === "string" &&
        typeof item.audience === "string" && typeof item.voice === "string" && typeof item.series === "string" &&
        (item.intro === undefined || typeof item.intro === "string") &&
        Array.isArray(item.channels) && item.channels.every(id => feeds.some(feed => feed.channel === id)));
      attribution = result.attribution;
      $("credit").textContent = attribution;
      const roster = [...feeds, ...contributors];
      const available = new Set(roster.map(keyOf));
      for (const [id, record] of records) {
        if (available.has(id)) continue;
        if (isNew(record.saved) && !record.latest) {
          if (record.unconfirmed) record.error = "No save found yet. Try saving this contributor again.";
          record.unconfirmed = false;
          resume(record);
        } else if (dirty(record)) {
          record.unavailable = true;
          record.conflict = true;
          record.latest = null;
        } else records.delete(id);
      }
      roster.forEach(receive);
      if (selected === null) selected = feeds[0].channel;
      if (selected === "new") selected = newContributor();
      $("workspace").hidden = false;
      drawChoices();
      render();
    } catch {
      $("error").textContent = records.size ?
        "Couldn’t refresh profiles. Your edits are still in this tab. Try Refresh again." :
        "Couldn’t load profiles. Check that Studio is running, then try Refresh.";
      $("error").hidden = false;
    } finally {
      $("loading").hidden = true;
      loading = false;
      controls();
    }
  }

  function choose(key) {
    if (saving || key === selected || !records.has(key)) return;
    if (!active()) drawChoices();
    selected = key;
    render();
  }

  function drawChoices() {
    views.clear();
    $("channel").replaceChildren();
    for (const byline of [true, false]) {
      const list = $(byline ? "contributors" : "choices");
      list.replaceChildren();
      const group = node("optgroup");
      group.label = byline ? "Contributors" : "Project feeds";
      for (const [key, { saved }] of records) {
        if (Boolean(saved.id) !== byline) continue;
        const choice = node("button"), text = node("span"), title = node("strong"), note = node("small");
        choice.className = "channel-choice";
        choice.type = "button";
        choice.dataset[byline ? "contributor" : "channel"] = key;
        text.append(title, note);
        choice.append(text);
        choice.onclick = () => choose(key);
        list.append(choice);
        const option = new Option("", key);
        group.append(option);
        views.set(key, { choice, title, note, option });
      }
      if (group.children.length) $("channel").append(group);
    }
    const hasContributors = $("contributors").childElementCount > 0;
    $("roster-title").textContent = hasContributors ? "Contributors" : "Project feeds";
    $("feed-title").hidden = !hasContributors;
  }

  function updateChoices() {
    for (const [key, { choice, title, note, option }] of views) {
      const record = records.get(key), { saved } = record;
      const changed = dirty(record);
      title.textContent = saved.id ? saved.name || "New contributor" : saved.label;
      note.textContent = record.conflict ? "Review changes" : changed ? "Unsaved" :
        saved.id ? saved.channels.map(channelLabel).join(", ") || "Choose channels" : saved.name;
      choice.dataset.dirty = String(changed);
      choice.setAttribute("aria-pressed", String(key === selected));
      option.textContent = title.textContent + " · " + note.textContent;
    }
    $("channel").value = selected;
    const count = unsaved().length;
    $("unsaved").hidden = !count;
    $("unsaved").textContent = count + " unsaved";
  }

  function drawChannels(draft) {
    const options = $("channel-options");
    options.replaceChildren();
    for (const { channel, label } of feeds) {
      const item = node("label"), check = node("input");
      check.type = "checkbox";
      check.name = "channels";
      check.value = channel;
      check.checked = draft.channels.includes(channel);
      item.append(check, node("span", label));
      options.append(item);
    }
  }

  function artwork() {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 360 110");
    svg.setAttribute("preserveAspectRatio", "none");
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    const phase = [...records.keys()].indexOf(selected) * .55;
    for (let i = 0; i < 15; i++) {
      const path = document.createElementNS(svg.namespaceURI, "path");
      const x = 100 + Math.sin(phase + i * .12) * 40;
      const y = 20 + i * 5;
      path.setAttribute("d", "M-20 " + y + " C" + x + " " + (190 - 7*i) + " " + (320 - x) + " " +
        (-135 + 12*i) + " 380 " + (92 - 3*i));
      path.setAttribute("opacity", String(.3 + i * .04));
      svg.append(path);
    }
    $("cover").replaceChildren(svg);
  }

  function learning(record) {
    const { saved, draft } = record;
    const scopeChanged = saved.id ? !sameChannels(draft.channels, saved.channels) : draft.name.trim() !== saved.name;
    const showCues = draft.learn && saved.learn && !scopeChanged;
    $("lessons").hidden = !showCues;
    $("approved").hidden = !showCues || !saved.approved;
    let note = "";
    if (!draft.learn) note = "With learning off, new draft sets neither use nor contribute style cues.";
    else if (isNew(saved)) note = "Style cues will appear as you approve drafts for this contributor.";
    else if (scopeChanged) note = saved.id ? "Save to see cues for the selected channels." :
      "Each editorial name has its own history on this channel. Save to see cues for this name.";
    else if (!saved.learn) note = "Save to see approval history for this profile.";
    else if (!saved.lessons.length) note = "As you approve drafts, Studio summarizes patterns in wording and structure here.";
    else if (saved.id) note = "These cues summarize approved drafts across this contributor’s selected channels.";
    $("learning-note").textContent = note;
  }

  function canUseSaved(record) {
    return record && record.saved.bio && !dirty(record) && !record.conflict && !record.unconfirmed && !isNew(record.saved);
  }

  function preview() {
    const record = active(), { saved, draft } = record;
    const changed = dirty(record), fresh = isNew(saved);
    const name = draft.name.trim() || (saved.id ? "Pen name" : "Editorial name");
    const audience = line(draft.audience).trim().replace(/\.$/, "") || "your audience";
    const description = line(draft.intro || "").trim() || "For " + audience + ".";
    const suffix = draft.ticker ? " · $SYS" : "";
    const credit = projectName(name) ? attribution : name + " · " + attribution;
    $("bio-heading").textContent = changed || fresh ? "Bio preview" : "Public bio";
    $("bio").textContent = changed || fresh ? credit + ". " + description + suffix : saved.bio;
    $("copy").hidden = !canUseSaved(record);
    $("copy-status").textContent = changed || fresh ? (saved.id ? "Save to copy the bio or start drafting." :
      "Save the profile to copy its bio.") : "";
    const ready = Boolean(saved.id && canUseSaved(record));
    $("jump-bio").hidden = !saved.id;
    $("jump-bio").textContent = ready ? "Bio and drafts ↓" : "Bio preview ↓";
    $("draft-status").hidden = !ready;
    if (ready) manage.href = "/contributors/?contributor=" + saved.id + "&view=channels";
    else manage.removeAttribute("href");
    for (const [id, path] of [["prepare", "/outreach/"], ["write-column", "/columns/"]]) {
      $(id).hidden = !ready;
      if (ready) $(id).href = path + "?contributor=" + saved.id;
      else $(id).removeAttribute("href");
    }
    learning(record);
    $("state").classList.toggle("dirty", changed);
    $("state").textContent = changed ? "Unsaved changes" : fresh ? "Not saved" : saved.updated_at ?
      "Updated " + new Date(saved.updated_at * 1000).toLocaleDateString(undefined, { month: "short", day: "numeric" }) : "Studio default";
    for (const [key, [min, max]] of Object.entries(limits)) {
      if (!(key in draft)) continue;
      const count = Array.from(draft[key]).length;
      $(key + "-count").textContent = count + " / " + max;
      $(key + "-count").classList.toggle("invalid", count > max || (count > 0 && count < min));
    }
    $("discard").hidden = (!changed && !fresh) || Boolean(record.latest);
    $("discard").textContent = fresh ? "Cancel" : "Discard changes";
    $("problem").hidden = !record.error;
    $("problem").textContent = record.error || "";
    updateChoices();
    controls();
  }

  function showConflict() {
    const { conflict, latest, unavailable } = active();
    $("conflict").hidden = !conflict;
    $("comparison").hidden = !latest;
    $("latest").replaceChildren();
    if (!conflict) return;
    $("conflict-note").textContent = unavailable ?
      "This profile is unavailable. Your edits are still in this tab. Refresh when it returns." : latest ?
      "Keeping your edits carries over only the fields you changed. Review the result before saving." :
      "Your edits are still in this tab. Refresh to compare them with the latest saved profile.";
    if (latest) {
      for (const [key, label] of Object.entries(labels)) {
        if (!(key in latest)) continue;
        const value = typeof latest[key] === "boolean" ? (latest[key] ? "On" : "Off") :
          key === "channels" ? latest.channels.map(channelLabel).join(", ") : latest[key] || "None";
        $("latest").append(node("dt", key === "name" && latest.id ? "Pen name" : label), node("dd", value));
      }
    }
  }

  function fitTextareas() {
    if (CSS.supports("field-sizing", "content") || $("editor").hidden) return;
    for (const area of [$("audience"), $("intro"), $("voice")]) {
      if (area.disabled) continue;
      area.rows = area.id === "voice" ? 4 : 2;
      while (area.scrollHeight > area.clientHeight + 1 && area.rows < 12) area.rows++;
    }
  }

  function render(message = "") {
    $("unknown").hidden = Boolean(active());
    $("editor").hidden = $("preview").hidden = !active();
    if (!active()) {
      $("jump-bio").hidden = true;
      $("channel").add(new Option("Choose a profile…", ""));
      updateChoices();
      $("channel").value = "";
      controls();
      return;
    }
    const { saved, draft } = active();
    const byline = Boolean(saved.id);
    const query = byline ? "contributor=" + (isNew(saved) ? "new" : saved.id) : "channel=" + encodeURIComponent(selected);
    history.replaceState(null, "", location.pathname + "?" + query);
    $("workspace").dataset.channel = byline ? "byline" : selected;
    $("heading").textContent = byline ? saved.name || "New contributor" : saved.label;
    $("starter-section").hidden = !isNew(saved) || !starters.length;
    if (!$("starter-section").hidden) {
      $("starter").replaceChildren(new Option("Blank contributor", ""),
        ...starters.map(item => new Option(item.name + " · " + item.channels.map(channelLabel).join(", "), item.name)));
      $("starter").value = active().starter || "";
    }
    $("name-label").textContent = byline ? "Pen name" : "Editorial name";
    $("name-help").textContent = byline ?
      "Choose an original pen name. The project credit links it to " + attribution + ". Saving creates no social account." :
      "Use a publication name. Keep links, handles and private details out of the profile.";
    $("audience-help").textContent = byline ? "Who are you writing for? This guides drafts across the selected channels." :
      "Who are you writing for? This appears in the public bio.";
    $("learn-help").textContent = byline ?
      "Each writer uses this contributor’s approved style cues for its own channel and editorial desk." :
      "Use writing patterns from up to eight drafts approved for this channel and editorial name.";
    $("byline-fields").hidden = $("intro-field").hidden = !byline;
    $("series").disabled = $("destinations").disabled = $("intro").disabled = $("ticker").disabled = !byline;
    $("ticker").checked = draft.ticker === true;
    if (byline) drawChannels(draft);
    for (const key of Object.keys(limits)) {
      if ($(key).value !== draft[key]) $(key).value = draft[key] || "";
      $(key).setCustomValidity("");
    }
    $("learn").checked = draft.learn;
    $("approved").textContent = "Based on " + saved.approved + (saved.approved === 1 ? " recent approval" : " recent approvals");
    $("lessons").replaceChildren(...saved.lessons.map(text => node("li", text)));
    $("status").textContent = message;
    fitTextareas();
    artwork();
    showConflict();
    preview();
    showSelectedContributor();
  }

  function showSelectedContributor() {
    if (!active()?.saved.id) return;
    const choice = views.get(selected)?.choice, roster = $("contributors");
    if (choice?.offsetHeight && (choice.offsetTop < roster.scrollTop ||
        choice.offsetTop + choice.offsetHeight > roster.scrollTop + roster.clientHeight)) {
      roster.scrollTop = choice.offsetTop - 5;
    }
  }

  $("fields").oninput = event => {
    const field = event.target;
    if (field === $("starter")) return;
    field.setCustomValidity("");
    const record = active();
    if ((field.name === "audience" || field.name === "intro") && field.value !== line(field.value)) {
      const caret = line(field.value.slice(0, field.selectionStart)).length;
      field.value = line(field.value);
      field.setSelectionRange(caret, caret);
    }
    if (field.tagName === "TEXTAREA") fitTextareas();
    if (field.name === "channels") {
      record.draft.channels = Array.from($("channel-options").querySelectorAll(":checked"), box => box.value);
      $("channel-options").querySelector("input").setCustomValidity("");
    } else {
      record.draft[field.name] = field.type === "checkbox" ? field.checked : field.value;
    }
    if (!record.unconfirmed) record.error = "";
    $("status").textContent = "";
    preview();
  };

  function validate(draft) {
    for (const [key, [min, max]] of Object.entries(limits)) {
      if (!(key in draft)) continue;
      const count = Array.from(draft[key]).length;
      const problem = count < min || count > max ? "Use " + min + "–" + max + " characters." :
        key === "name" && draft.channels && projectName(draft.name) ?
          attribution + " is reserved for the project. Choose a distinct pen name." :
        /@|https?:\/\/|www\./i.test(draft[key]) ? "Remove links and handles from this field." : "";
      $(key).setCustomValidity(problem);
      if (problem) {
        $(key).reportValidity();
        return false;
      }
    }
    if (draft.channels && !draft.channels.length) {
      const first = $("channel-options").querySelector("input");
      first.setCustomValidity("Choose at least one channel.");
      first.reportValidity();
      return false;
    }
    return true;
  }

  $("editor").onsubmit = async event => {
    event.preventDefault();
    if ($("save").disabled) return;
    const record = active();
    const draft = normalized(record.draft);
    if (!validate(draft)) return;
    const byline = Boolean(record.saved.id);
    const identity = byline ? { id: record.saved.id } : { channel: record.saved.channel };
    saving = true;
    record.error = "";
    $("status").textContent = "";
    controls();
    let compare = false;
    try {
      const payload = { ...identity, version: record.saved.version, ...draft };
      // Preserve legacy records while sending explicit clears for saved options.
      if (byline) {
        if (!draft.intro && !record.saved.intro) delete payload.intro;
        if (!draft.ticker && !record.saved.ticker) delete payload.ticker;
      }
      const result = await request(payload);
      const profile = byline ? result.contributor : result.profile;
      if (!complete(profile, byline) || keyOf(profile) !== selected ||
          profile.version !== record.saved.version + 1 || !matches(draft, profile)) throw new Error();
      records.set(selected, recordFor(profile));
      render(byline ? "Contributor saved." : "Profile saved.");
    } catch (error) {
      if (error.status === 409) {
        record.conflict = true;
        record.rejection = error.message;
        compare = true;
      } else {
        record.unconfirmed = error.status !== 400;
        record.error = error.status === 400 ? error.message :
          "Studio couldn’t confirm the save. Your edits are here. Refresh before trying again.";
      }
      render();
    } finally {
      saving = false;
      controls();
    }
    if (compare) await refresh();
  };

  function discard() {
    const record = active();
    const label = record.saved.label || record.saved.name || "this contributor";
    if (dirty(record) && !confirm("Discard your unsaved changes to " + label + "?")) return;
    if (record.unavailable || (isNew(record.saved) && !record.latest)) {
      records.delete(selected);
      if (isNew(record.saved)) selected = records.has(returnTo) ? returnTo : feeds[0].channel;
      drawChoices();
      render();
      return;
    }
    records.set(selected, recordFor(record.latest || record.saved));
    render("Showing saved profile.");
  }
  $("keep").onclick = () => {
    const { saved, draft, latest } = active();
    if (!latest) return;
    const record = recordFor(latest);
    const clean = normalized(draft);
    for (const key of Object.keys(clean)) {
      if (key === "channels") {
        // Merge channel choices individually so a collaborator's other additions survive.
        record.draft.channels = feeds.map(feed => feed.channel).filter(id => {
          const chosen = draft.channels.includes(id);
          return chosen !== saved.channels.includes(id) ? chosen : latest.channels.includes(id);
        });
      } else if (!sameField(clean, saved, key)) record.draft[key] = draft[key];
    }
    records.set(selected, record);
    render("Review your edits before saving.");
  };
  $("accept").onclick = $("discard").onclick = discard;
  $("copy").onclick = async () => {
    const record = active();
    if (!canUseSaved(record)) return;
    try {
      await navigator.clipboard.writeText(record.saved.bio);
      if (record === active() && !dirty(record)) $("copy-status").textContent = "Bio copied.";
    } catch {
      if (record !== active() || dirty(record)) return;
      window.getSelection()?.selectAllChildren($("bio"));
      $("copy-status").textContent = "Bio selected. Use Copy on your device.";
    }
  };
  $("add-contributor").onclick = () => {
    if (!pendingId()) returnTo = selected;
    selected = newContributor();
    drawChoices();
    render();
    ($("starter-section").hidden ? $("name") : $("starter")).focus();
  };
  $("starter").onchange = event => {
    const record = active();
    if (!isNew(record.saved) || saving) return;
    if (dirty(record) && !confirm("Replace the unsaved details in this new contributor?")) {
      $("starter").value = record.starter || "";
      return;
    }
    const example = starters.find(item => item.name === event.target.value);
    record.starter = example?.name;
    record.draft = example ? recordFor({ ...example, id: selected, learn: false, ticker: false }).draft : recordFor(record.saved).draft;
    record.error = "";
    render();
  };
  $("channel").onchange = event => choose(event.target.value);
  $("unsaved").onclick = () => {
    const drafts = unsaved();
    const index = drafts.indexOf(active());
    if (drafts.length) choose(keyOf(drafts[(index + 1) % drafts.length].saved));
    $("name").focus();
  };
  $("reload").onclick = refresh;
  window.addEventListener("resize", fitTextareas);
  window.addEventListener("resize", showSelectedContributor);
  window.addEventListener("beforeunload", event => {
    if (saving || unsaved().length) {
      event.preventDefault();
      event.returnValue = "";
    }
  });
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) refresh();
  });
  refresh();
})();
