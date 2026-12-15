"use strict";

(() => {
  const $ = id => document.getElementById(id);
  const limits = { name: [2, 42], audience: [3, 100], voice: [10, 360] };
  const labels = { name: "Editorial name", audience: "Audience", voice: "Writing direction", learn: "Learn from approved drafts" };
  const fields = Object.keys(labels);
  const records = new Map();
  let selected = new URLSearchParams(location.search).get("channel");
  let attribution = $("credit").textContent;
  let loading = false, saving = false;
  const active = () => records.get(selected);
  const values = profile => Object.fromEntries(fields.map(key => [key, profile[key]]));
  function normalized(draft) {
    const clean = { ...draft };
    for (const key of Object.keys(limits)) clean[key] = draft[key].trim();
    return clean;
  }
  const matches = (a, b) => fields.every(key => a[key] === b[key]);
  const dirty = record => !matches(normalized(record.draft), record.saved);
  const unsaved = () => [...records.values()].filter(dirty);
  const recordFor = profile => ({ saved: profile, draft: values(profile) });
  function complete(profile) {
    return typeof profile?.channel === "string" && profile.channel.length > 0 &&
      ["label", "name", "audience", "voice", "bio"].every(key => typeof profile[key] === "string") &&
      typeof profile.learn === "boolean" && Number.isInteger(profile.version) && Array.isArray(profile.lessons);
  }

  function node(tag, text) {
    const element = document.createElement(tag);
    if (text) element.textContent = text;
    return element;
  }

  async function request(payload) {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 12000);
    try {
      const response = await fetch("/api/profiles", {
        method: payload ? "POST" : "GET", credentials: "same-origin", cache: "no-store",
        redirect: "error", signal: controller.signal,
        ...(payload ? { headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) } : {}),
      });
      const result = await response.json();
      if (!response.ok || result.error) {
        const error = new Error(result.error || "Studio could not complete this request.");
        error.status = response.status;
        throw error;
      }
      return result;
    } finally { clearTimeout(timeout); }
  }

  // Keep drafts only in this tab. Refreshes update approval counts without replacing unsaved writing.
  function receive(profile) {
    const current = records.get(profile.channel);
    if (current && profile.version < (current.latest || current.saved).version) return;
    // A lost acknowledgement can be reconciled from the next read. Compare what was
    // submitted, while leaving the original input in the editor until it is confirmed.
    if (!current || !dirty(current) ||
        (profile.version > current.saved.version && matches(normalized(current.draft), profile))) {
      records.set(profile.channel, recordFor(profile));
    } else {
      if (current.unconfirmed) current.error = "";
      current.unconfirmed = false;
      if (current.unavailable) current.conflict = current.unavailable = false;
      if (current.saved.version !== profile.version) {
        current.conflict = true;
        current.latest = profile;
      } else {
        current.saved = profile;
      }
    }
  }

  function controls() {
    $("reload").disabled = saving || loading;
    $("fields").disabled = saving || !active();
    $("chooser").inert = saving;
    $("save").textContent = saving ? "Saving…" : "Save profile";
    $("save").disabled = saving || loading || !active() || !dirty(active()) || active().conflict || active().unconfirmed;
    $("discard").disabled = saving;
    $("keep").disabled = $("accept").disabled = loading || saving;
  }

  async function refresh() {
    if (loading || saving) return;
    loading = true;
    controls();
    $("error").hidden = true;
    try {
      const result = await request();
      if (!result.profiles?.length || !result.profiles.every(complete)) throw new Error("Incomplete profiles.");
      attribution = result.attribution || attribution;
      $("credit").textContent = attribution;
      const available = new Set(result.profiles.map(item => item.channel));
      for (const [id, record] of records) {
        if (available.has(id)) continue;
        if (dirty(record)) {
          record.unavailable = true;
          record.conflict = true;
          record.latest = null;
        } else records.delete(id);
      }
      result.profiles.forEach(receive);
      if (selected === null) selected = result.profiles[0].channel;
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

  function choose(channel) {
    if (saving || channel === selected || !records.has(channel)) return;
    if (!active()) drawChoices();
    selected = channel;
    render();
  }

  function drawChoices() {
    $("choices").replaceChildren();
    $("channel").replaceChildren();
    for (const { saved } of records.values()) {
      const choice = node("button"), text = node("span");
      choice.className = "channel-choice";
      choice.type = "button";
      choice.dataset.channel = saved.channel;
      text.append(node("strong", saved.label), node("small"));
      choice.append(text);
      choice.onclick = () => choose(saved.channel);
      $("choices").append(choice);
      $("channel").add(new Option(saved.label, saved.channel));
    }
  }

  function updateChoices() {
    for (const [index, choice] of [...$("choices").children].entries()) {
      const channel = choice.dataset.channel;
      const record = records.get(channel);
      const changed = dirty(record);
      const label = record.conflict ? "Review changes" : changed ? "Unsaved" : record.saved.name;
      choice.querySelector("small").textContent = label;
      choice.dataset.dirty = String(changed);
      choice.setAttribute("aria-pressed", String(channel === selected));
      $("channel").options[index].textContent = record.saved.label + " · " + label;
    }
    $("channel").value = selected;
    const count = unsaved().length;
    $("unsaved").hidden = !count;
    $("unsaved").textContent = count + " unsaved";
  }

  function artwork() {
    // A small line illustration for each channel, drawn without remote fonts or images.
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

  function preview() {
    const record = active(), { saved, draft } = record;
    const changed = dirty(record);
    const name = draft.name.trim() || "Editorial name";
    const audience = draft.audience.trim().replace(/\.$/, "") || "your audience";
    $("bio-heading").textContent = changed ? "Bio preview" : "Public bio";
    $("bio").textContent = changed ? name + " · " + attribution + ". For " + audience + "." : saved.bio;
    $("copy").hidden = changed || record.conflict || record.unconfirmed || !saved.bio;
    $("copy-status").textContent = changed ? "Save the profile to copy its bio." : "";
    const renamed = draft.name.trim() !== saved.name;
    const showCues = draft.learn && saved.learn && !renamed;
    $("lessons").hidden = !showCues;
    $("approved").hidden = !showCues || !saved.approved;
    $("learning-note").textContent = !draft.learn ? "With learning off, new draft sets neither use nor contribute style cues." :
      renamed ? "Each editorial name has its own history on this channel. Save to see cues for this name." :
      !saved.learn ? "Save to see approval history for this name." :
      !saved.lessons.length ? "As you approve drafts for this name, Studio summarizes patterns in wording and structure here." : "";
    $("state").classList.toggle("dirty", changed);
    $("state").textContent = changed ? "Unsaved changes" : saved.updated_at ?
      "Updated " + new Date(saved.updated_at * 1000).toLocaleDateString(undefined, { month: "short", day: "numeric" }) : "Studio default";
    for (const [key, [min, max]] of Object.entries(limits)) {
      const count = Array.from(draft[key]).length;
      $(key + "-count").textContent = count + " / " + max;
      $(key + "-count").classList.toggle("invalid", count < min || count > max);
    }
    $("discard").hidden = !changed || Boolean(record.latest);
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
      "This channel is unavailable. Your edits are still in this tab. Refresh when it returns." : latest ?
      "Keeping your edits carries over only the fields you changed. Review the result before saving." :
      "Your edits are still in this tab. Refresh to compare them with the latest saved profile.";
    if (latest) {
      for (const [key, label] of Object.entries(labels)) {
        const value = key === "learn" ? (latest.learn ? "On" : "Off") : latest[key];
        $("latest").append(node("dt", label), node("dd", value));
      }
    }
  }

  function render(message = "") {
    $("unknown").hidden = Boolean(active());
    $("editor").hidden = $("preview").hidden = !active();
    if (!active()) {
      $("channel").add(new Option("Choose a channel…", ""));
      updateChoices();
      $("channel").value = "";
      controls();
      return;
    }
    const { saved, draft } = active();
    history.replaceState(null, "", location.pathname + "?channel=" + encodeURIComponent(selected));
    $("workspace").dataset.channel = selected;
    $("heading").textContent = saved.label;
    for (const key of Object.keys(limits)) {
      if ($(key).value !== draft[key]) $(key).value = draft[key];
      $(key).setCustomValidity("");
    }
    $("learn").checked = draft.learn;
    $("approved").textContent = "Based on " + saved.approved + (saved.approved === 1 ? " recent approval" : " recent approvals");
    $("lessons").replaceChildren(...saved.lessons.map(text => node("li", text)));
    $("status").textContent = message;
    artwork();
    showConflict();
    preview();
  }

  $("fields").oninput = event => {
    const field = event.target;
    field.setCustomValidity("");
    const record = active();
    record.draft[field.name] = field.type === "checkbox" ? field.checked : field.value;
    if (!record.unconfirmed) record.error = "";
    $("status").textContent = "";
    preview();
  };

  function validate(draft) {
    for (const [key, [min, max]] of Object.entries(limits)) {
      const count = Array.from(draft[key]).length;
      const problem = count < min || count > max ? "Use " + min + "–" + max + " characters." :
        /@|https?:\/\/|www\./i.test(draft[key]) ? "Remove links and handles from this field." : "";
      $(key).setCustomValidity(problem);
      if (problem) {
        $(key).reportValidity();
        return false;
      }
    }
    return true;
  }

  $("editor").onsubmit = async event => {
    event.preventDefault();
    if ($("save").disabled) return;
    const record = active();
    const draft = normalized(record.draft);
    if (!validate(draft)) return;
    saving = true;
    record.error = "";
    $("status").textContent = "";
    controls();
    let compare = false;
    try {
      const { profile } = await request({ channel: selected, version: record.saved.version, ...draft });
      if (!complete(profile) || profile.channel !== selected || profile.version !== record.saved.version + 1 ||
          !matches(draft, profile)) throw new Error();
      records.set(selected, recordFor(profile));
      render("Profile saved.");
    } catch (error) {
      if (error.status === 409) {
        record.conflict = true;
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
    if (dirty(record) && !confirm("Discard your unsaved changes to " + record.saved.label + "?")) return;
    if (record.unavailable) {
      records.delete(selected);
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
    for (const key of fields) {
      if (clean[key] !== saved[key]) record.draft[key] = draft[key];
    }
    records.set(selected, record);
    render("Review your edits before saving.");
  };
  $("accept").onclick = $("discard").onclick = discard;
  $("copy").onclick = async () => {
    const record = active();
    if (dirty(record) || record.conflict || record.unconfirmed || !record.saved.bio) return;
    try {
      await navigator.clipboard.writeText(record.saved.bio);
      if (record === active() && !dirty(record)) $("copy-status").textContent = "Bio copied.";
    } catch {
      if (record !== active() || dirty(record)) return;
      window.getSelection()?.selectAllChildren($("bio"));
      $("copy-status").textContent = "Bio selected. Use Copy on your device.";
    }
  };
  $("channel").onchange = event => choose(event.target.value);
  $("unsaved").onclick = () => {
    const drafts = unsaved();
    const index = drafts.indexOf(active());
    if (drafts.length) choose(drafts[(index + 1) % drafts.length].saved.channel);
    $("name").focus();
  };
  $("reload").onclick = refresh;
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
