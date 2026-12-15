"use strict";

(() => {
  const $ = id => document.getElementById(id);
  const params = new URLSearchParams(location.search);
  let runId = params.get("run"), setId = params.get("set"), channel = params.get("channel") || null;
  let chosen = [...new Set(params.getAll("channel").filter(Boolean))], pressedOrder;
  const validId = id => typeof id === "string" && /^[0-9a-f]{32}$/.test(id);
  // An explicit edition must resolve on this run. Never turn a stale handoff into a feed order.
  const editions = params.getAll("edition");
  let editionId = !editions.length ? null :
    editions.length === 1 && validId(editions[0]) && params.getAll("run").length === 1 && validId(runId) &&
      params.getAll("set").length <= 1 ? editions[0] : "invalid";
  const requested = params.getAll("contributor");
  // Only an omitted contributor selects the default feed. A malformed link must not place a feed order.
  let authorId = !requested.length ? "" : requested.length === 1 && validId(requested[0]) ? requested[0] : "invalid";
  let acceptedAuthor;
  if ((authorId || editionId) && !setId) setId = "new";
  let data, online = false, saving = false, editing = null, disposeArt;
  let timer, pending, messageTimer;
  const active = ["queued", "drafting", "checking"];
  const reviewable = ["review", "approved"];
  const stages = {
    active: "In progress",
    queued: "Queued", drafting: "Drafting", checking: "Checking sources", review: "Your review",
    revising: "Revising draft", revise: "Needs edits", approved: "Approved", failed: "Failed", blocked: "On hold", cancelled: "Cancelled",
  };
  const shortBriefs = {
    x: "One checkable observation",
    instagram: "Carousel and caption",
    telegram: "Community briefing",
    discord: "Mini workshop with a question",
    reddit: "Explainer with a counterpoint",
    developer: "Public technical discussion",
    media: "A fact sheet for journalists",
    partnership: "A voluntary teaching session",
  };
  const symbols = {
    x: "M4 3h5l12 18h-5zM20 3l-6.6 7.6M10.8 13.5 4 21",
    instagram: "M8 3h8q5 0 5 5v8q0 5-5 5H8q-5 0-5-5V8q0-5 5-5ZM16 12a4 4 0 1 1-8 0 4 4 0 0 1 8 0ZM17 7h.1",
    telegram: "M2 11 22 3l-4 18-7-5-4 3v-5L18 7l-8 8M2 11l5 3",
    discord: "M9 5 5 6Q2 11 2 17l5 2 1-2M15 5l4 1q3 5 3 11l-5 2-1-2M6 8q6-2 12 0M6 16q6 3 12 0M9 12v1m6-1v1",
    reddit: "M4 13a8 6 0 1 0 16 0 8 6 0 1 0-16 0ZM5 10C2 6 0 12 4 13M19 10c3-4 5 2 1 3M12 7l1-5 5 1M19 3h.2M9 12h.1m5.8 0h.1M9 15q3 2 6 0",
    developer: "M8 6 2 12l6 6m8-12 6 6-6 6M14 3l-4 18",
    media: "M4 4h14v14q0 3 3 2H5q-2 0-2-2V4Zm14 5h4v9q0 2-2 2M7 8h7M7 12h7M7 16h4",
    partnership: "M4 20v-1q0-5 5-5t5 5v1M12 7a3 3 0 1 1-6 0 3 3 0 0 1 6 0ZM16 5a3 3 0 0 1 0 6m1 3q4 0 4 5v1",
  };

  function node(tag, text, cls) {
    const el = document.createElement(tag);
    if (text !== undefined) el.textContent = text;
    if (cls) el.className = cls;
    return el;
  }
  function button(text, cls, onClick) {
    const el = node("button", text, cls);
    el.type = "button";
    el.addEventListener("click", onClick);
    return el;
  }
  function icon(id) {
    const el = node("span", "", "symbol");
    el.dataset.id = id;
    el.setAttribute("aria-hidden", "true");
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    const path = document.createElementNS(svg.namespaceURI, "path");
    path.setAttribute("d", symbols[id] || symbols.media);
    svg.append(path);
    el.append(svg);
    return el;
  }
  function say(text, error = false) {
    const el = $("message");
    clearTimeout(messageTimer);
    el.hidden = false;
    el.classList.toggle("warning", error);
    el.firstElementChild.textContent = text;
    messageTimer = setTimeout(() => { el.hidden = true; }, error ? 10000 : 4500);
  }
  $("message").lastElementChild.onclick = () => { $("message").hidden = true; };
  const run = () => data.runs.find(item => item.id === runId);
  const hasSetId = () => Boolean(setId && setId !== "new");
  const sets = () => data.campaigns.filter(item => item.run_id === runId);
  const campaign = () => sets().find(item => item.id === setId);
  const editionForRun = item => item && item.run_id === runId && validId(item.id) && item.work?.title && item.work.body &&
    Number.isSafeInteger(item.approved_at) && item.approved_at > 0 &&
    Number.isSafeInteger(item.work.version) && item.work.version > 0;
  const availableEditions = () => (data.editions || []).filter(editionForRun);
  const edition = () => {
    if (!editionId) return null;
    const item = hasSetId() ? campaign()?.edition : availableEditions().find(row => row.id === editionId);
    return editionForRun(item) && item.id === editionId ? item : null;
  };
  const sameEdition = item => (item.edition_id || "") === (editionId || "");
  const priority = items => items.find(item => item.status === "review") ||
    items.find(item => active.includes(item.status)) || items.find(item => item.status === "failed");
  function suggestedSet(items) {
    if (!channel) return priority(items);
    const matches = items.filter(set => !["cancelled", "blocked"].includes(set.status) && set.channels.includes(channel));
    return priority(matches) || matches[0];
  }
  const pieceFor = id => campaign()?.pieces?.find(piece => piece.channel === id);
  const spec = id => data.channels.find(item => item.id === id);
  const contributors = () => (data.contributors || []).filter(item => validId(item.id) && item.name &&
    Number.isSafeInteger(item.version) && item.version > 0 && Array.isArray(item.channels) && item.channels.length);
  const contributor = () => contributors().find(item => item.id === authorId);
  const authorKey = item => item && JSON.stringify([item.id, item.version, item.name, item.series, item.channels]);
  const authorReady = () => !authorId || Boolean(acceptedAuthor && acceptedAuthor === authorKey(contributor()));
  const authorName = item => item?.name ? [item.name, item.series].filter(Boolean).join(" · ") : "No saved byline";
  const savedName = (set, id) => authorName(set.bylines?.[id]);
  const savedKey = (set, id) => JSON.stringify([set.contributor_id || "", set.contributor_version, set.bylines?.[id],
    set.edition_id, set.edition]);
  function setLabel(set) {
    if (set.status === "blocked") return "";
    const names = [...new Set(set.channels.map(id => savedName(set, id)))];
    const source = set.edition_id ? "Edition " + set.edition_id.slice(0, 8) + " · " : "";
    return source + (set.contributor_id ? "Contributor" : "Feed") + " · " + (names.join(" / ") || "No saved byline");
  }
  function savedByline(set, id) {
    const line = node("p", set.contributor_id ? "Contributor · " : "Channel voice · ", "byline");
    line.append(node("strong", savedName(set, id)));
    return line;
  }
  const providerChanged = set => Boolean(set.provider && data.model_provider && set.provider !== data.model_provider);
  const canExport = piece => !editing && !$("workspace").hidden && online && run()?.eligible && piece?.status === "approved" &&
    ["checking", "failed", ...reviewable].includes(campaign()?.status) && Boolean(piece.text);
  function pieceStage(status) {
    if (campaign().status === "failed" && status === "checking") return "Check incomplete";
    if (campaign().status === "failed" && status === "revising") return "Revision incomplete";
    return stages[status];
  }

  // Refresh only changed regions. Polling must leave selections, open citations and active edits intact.
  const signatures = new Map();
  function update(id, state, draw) {
    const signature = JSON.stringify(state);
    if (signatures.get(id) === signature) return;
    const host = $(id);
    host.replaceChildren();
    draw(host);
    signatures.set(id, signature);
  }
  function clearArt() {
    disposeArt?.();
    disposeArt = undefined;
    $("art").hidden = true;
    $("art").replaceChildren();
  }
  function clearDraft() {
    clearArt();
    $("detail").replaceChildren();
    signatures.delete("detail");
    editing = null;
  }
  function discardEdits() {
    clearDraft();
    render();
  }
  // Keep unsaved work only in this tab. A hold removes the editor and all its citations from
  // the page. Reattach them only to the original run, set and channel when available again.
  function protectEdits(set) {
    const unavailable = editing && ($("workspace").hidden || !run()?.eligible || runId !== editing.runId ||
      set?.id !== editing.setId || ["blocked", "cancelled"].includes(set.status) ||
      editing.piece.channel !== channel || !set.channels.includes(channel) || !pieceFor(channel));
    $("paused-edit").hidden = !unavailable;
    if (unavailable && !editing.nodes) {
      $("save").disabled = true;
      editing.nodes = Array.from($("detail").childNodes);
      $("detail").replaceChildren();
    } else if (!unavailable && editing?.nodes) {
      $("detail").replaceChildren(...editing.nodes);
      editing.nodes = null;
    }
  }
  function selection() {
    return Array.from($("channels").querySelectorAll(":checked"), el => el.value);
  }
  function billing(provider) {
    return provider === "codex" ? "your Codex plan" :
      provider === "api" ? "OpenAI API credits" : "your live model";
  }
  const channelSettings = node("a", "Channel settings");
  channelSettings.id = "contributor-channels";
  $("contributor-link").before(channelSettings);
  function renderAuthors() {
    const authors = contributors(), current = contributor();
    if (acceptedAuthor === undefined) acceptedAuthor = authorKey(current) || null;
    update("contributor", [authors, authorId], select => {
      select.add(new Option("Default channel voices", ""));
      for (const author of authors) select.add(new Option(authorName(author), author.id));
      if (authorId && !current) select.add(new Option("Unavailable contributor", authorId));
      select.value = authorId;
    });
    const link = $("contributor-link");
    link.href = "/profiles/?contributor=" + (current?.id || "new");
    link.textContent = current ? "Edit contributor" : "Add contributor";
    channelSettings.hidden = !current;
    if (current) channelSettings.href = "/contributors/?contributor=" + current.id + "&view=channels";
    else channelSettings.removeAttribute("href");
    const ready = authorReady();
    $("accept-author").hidden = !current || ready;
    const note = $("author-note");
    note.hidden = !authorId;
    note.className = ready ? "muted" : "warning";
    note.textContent = !authorId ? "" : !current ? "This contributor is unavailable. Choose an author to continue." :
      !ready ? "This contributor changed. Review the updated profile before continuing." :
      "Writes for " + current.channels.map(id => spec(id)?.label || id).join(", ") + ".";
    if (ready && current && chosen.some(id => !current.channels.includes(id))) {
      chosen = [];
      channel = null;
      say("Choose channels available to this contributor.", true);
    }
    return current;
  }
  function updateBrief() {
    const channels = selection(), count = channels.length, author = contributor();
    if (!authorReady() || (author && channels.some(id => !author.channels.includes(id)))) {
      $("selection").textContent = "Check the author";
      $("create").dataset.reopen = "";
      $("create").textContent = "Prepare drafts";
      $("create").disabled = true;
      $("cost").hidden = $("model").hidden = true;
      $("cost").textContent = $("model").textContent = "";
      return;
    }
    // An existing set belongs to its original author, even if that profile has changed.
    const existing = count && sets().find(set => sameEdition(set) && !["blocked", "cancelled"].includes(set.status) &&
      (set.contributor_id || "") === authorId && set.channels.length === count &&
      set.channels.every(id => channels.includes(id)));
    $("create").dataset.reopen = existing?.id || "";
    $("selection").textContent = count === 0 ? "Choose one or more" :
      count === 1 ? spec(channels[0]).label + " selected" : count + " channels selected";
    if (author && !existing) $("selection").append(node("small", "By " + author.name));
    if (existing) {
      const byline = !existing.contributor_id && count > 1 ? "Channel voices" : setLabel(existing);
      $("selection").append(node("small", byline));
      $("cost").hidden = false;
      $("cost").textContent = "This draft set already exists. Opening it uses no new model calls.";
      $("model").hidden = true;
      $("model").textContent = "";
      $("create").textContent = "Open draft set";
      $("create").disabled = !online || saving || !run()?.eligible;
      return;
    }
    const configured = data.model_configured !== false;
    $("cost").hidden = !count || !configured;
    $("cost").textContent = count && configured
      ? 2 * count + " planned model calls use " + billing(data.model_provider) + ". Rewrites, rechecks and length fixes can add calls."
      : "";
    $("model").hidden = configured && data.model_available;
    $("model").textContent = configured && data.model_available ? "" :
      configured ? "AI is paused. Drafting will start when it resumes." :
      "Set up a live model in Studio to prepare drafts.";
    const action = data.model_available ? "Prepare" : "Queue";
    $("create").textContent = action + (count === 1 ? " draft" : " drafts");
    $("create").disabled = !count || !online || !configured || saving || !run()?.eligible;
  }
  function compose() {
    $("brief-title").textContent = run().topic;
    const choices = availableEditions();
    $("edition-label").hidden = !choices.length;
    update("edition", [choices, editionId], host => {
      host.add(new Option("Checked research only", ""));
      for (const item of choices) {
        host.add(new Option("v" + item.work.version + " · " + item.id.slice(0, 8) + " · " + item.work.title, item.id));
      }
      host.value = editionId || "";
    });
    const author = renderAuthors(), ready = authorReady();
    const focused = $("channels").contains(document.activeElement) && document.activeElement;
    update("channels", [runId, data.channels, authorId, authorKey(author), ready], host => {
      for (const item of data.channels) {
        const label = node("label", "", "option");
        const copy = node("span");
        copy.append(node("strong", item.label), node("small", shortBriefs[item.id] || item.description));
        if (!authorId && item.profile) copy.append(node("small", "Voice · " + item.profile));
        const check = node("input");
        check.type = "checkbox";
        check.value = item.id;
        check.disabled = !ready || Boolean(author && !author.channels.includes(item.id));
        check.checked = chosen.includes(item.id);
        label.append(icon(item.id), copy, check);
        host.append(label);
        if (focused && focused.value === item.id) check.focus({ preventScroll: true });
      }
    });
    updateBrief();
  }
  const localTime = seconds => new Date(seconds * 1000).toLocaleString(undefined, {
    year: "numeric", month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
  });
  function reminders() {
    const rows = (data.upcoming || []).filter(r => validId(r.id) && validId(r.run_id) && r.publish_after > 0);
    const now = Date.now() / 1000;
    const count = rows.filter(r => r.publish_after <= now).length;
    $("calendar").hidden = !rows.length;
    $("calendar-count").textContent = "Review reminders · " + rows.length + (count ? " · " + count + " due" : "");
    update("reminders", [rows, count], host => {
      for (const row of rows) {
        const a = node("a");
        a.href = "/outreach/?run=" + row.run_id + "&set=new&edition=" + row.id;
        const due = row.publish_after <= now;
        a.append(node("span", (due ? "Due · " : "") + localTime(row.publish_after), due ? "warning" : "muted"),
          row.title + " · v" + row.work_version + " · " + row.id.slice(0, 8));
        host.append(a);
      }
    });
  }
  function showEdition(item) {
    $("public-edition").hidden = !item;
    $("edition-name").textContent = item ? "Approved edition · v" + item.work.version + " · " + item.work.title : "";
    update("edition-content", item, host => {
      if (!item) return;
      const {work} = item;
      host.append(node("p", "Approved " + localTime(item.approved_at) +
        (item.publish_after ? " · Review reminder " + localTime(item.publish_after) : ""), "muted"),
        node("p", work.body));
      for (const [i, frame] of (work.story?.frames || []).entries()) {
        host.append(node("p", "Frame " + (i + 1) + " · " + frame.scene, "muted"), node("p", frame.caption));
      }
      for (const source of work.sources || []) host.append(node("p", source.title + "\n" + source.url, "muted"));
      host.append(node("p", "Edition " + item.id + "\nResearch " + item.run_id, "muted"));
    });
  }
  function pickers() {
    const choices = sets();
    const date = new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
    update("run", [data.runs, runId], host => {
      if (!run()) host.add(new Option("Choose a research run", ""));
      for (const item of data.runs) {
        const status = item.eligible ? stages[item.outreach_status] : "On hold";
        host.add(new Option((status ? status + " · " : "") + (item.topic || "Unavailable run"), item.id));
      }
      host.value = run()?.id || "";
    });
    update("campaign", [choices.map(c => [c.id, c.status, c.channels, setLabel(c)]), setId], host => {
      for (const item of choices) {
        const when = date.format(new Date(item.created_at * 1000));
        const label = item.channels.map(id => spec(id)?.label || id).join(", ");
        const title = [setLabel(item), label, stages[item.status], when].filter(Boolean).join(" · ");
        host.add(new Option(title, item.id));
      }
      if (!campaign()) host.add(new Option(hasSetId() ? "Set unavailable" : "New draft set", setId || "new"));
      host.value = setId || "new";
    });
    $("campaign-label").hidden = !choices.length;
    $("new").hidden = !hasSetId() || !run()?.eligible;
    $("new").textContent = editionId && (!$("missing").hidden || !$("hold").hidden) ? "New from research" : "+ New set";
    $("run").disabled = $("campaign").disabled = $("new").disabled = Boolean(editing || saving);
    const query = new URLSearchParams();
    if (runId) query.set("run", runId);
    document.querySelectorAll(".dashboard").forEach(link => { link.href = query.size ? "/?" + query : "/"; });
    if (setId) query.set("set", setId);
    if (editionId) query.set("edition", editionId);
    if (authorId) query.set("contributor", authorId);
    if (channel) query.set("channel", channel);
    if (setId === "new") {
      for (const id of chosen) if (id !== channel) query.append("channel", id);
    }
    history.replaceState(null, "", location.pathname + (query.size ? "?" + query : ""));
  }
  function chooseSet(id, target = null) {
    if (editing || saving) return;
    if (id !== "new") {
      const set = sets().find(item => item.id === id);
      authorId = set?.contributor_id || "";
      editionId = set?.edition_id || null;
    } else if (!$("missing").hidden || !$("hold").hidden) editionId = null;
    acceptedAuthor = undefined;
    setId = id;
    channel = target;
    chosen = target ? [target] : [];
    signatures.delete("channels");
    render();
    refresh();
  }
  function render() {
    if (!runId && hasSetId()) {
      // Resolve a direct set link before applying the desk's default review priority.
      runId = data.campaigns.find(item => item.id === setId)?.run_id;
    } else if (!runId) {
      const focus = authorId ? null : suggestedSet(data.campaigns);
      runId = focus?.run_id || data.runs.find(item => item.eligible)?.id;
      if (!setId) setId = focus?.id;
    }
    if (!setId && run()?.eligible) {
      const choices = sets().filter(sameEdition);
      setId = suggestedSet(choices)?.id || (!channel && choices[0]?.id) || "new";
    }
    const set = campaign();
    const missingSet = hasSetId() && !set;
    const empty = !missingSet && !runId && !data.runs.length;
    const held = !missingSet && !empty && (!run()?.eligible || set?.status === "blocked");
    if (editionId === null && set && !held) editionId = set.edition_id || "";
    if (!authorId && set?.contributor_id && !held) authorId = set.contributor_id;
    const wrongAuthor = set && authorId && authorId !== set.contributor_id;
    // A held set has no channels. Preserve the requested channel until its data returns.
    if (set && !held && !channel) {
      const actionable = set.status === "failed" ? ["review", "approved"] : ["revise", "review"];
      channel = set.pieces.find(p => actionable.includes(p.status))?.channel || set.channels[0];
    }
    const unavailable = set ? channel && (!spec(channel) || !set.channels.includes(channel)) :
      setId === "new" && chosen.some(id => !spec(id));
    const wrongEdition = (set && !sameEdition(set)) || (editionId && !edition());
    const missing = missingSet || (!held && !empty && (unavailable || wrongAuthor || wrongEdition));
    if (missing && wrongEdition) {
      $("missing").querySelector("h2").textContent = "Edition unavailable";
      $("missing").querySelector("p").textContent = "This edition is unavailable for the selected research or set. Check its approval on Aster’s desk.";
    } else if (missing && wrongAuthor) {
      $("missing").querySelector("h2").textContent = "Contributor unavailable for this set";
      $("missing").querySelector("p").textContent = "This draft belongs to another author. Choose the correct set or start a new one.";
    } else if (missing) {
      const label = spec(channel)?.label || "Requested channel";
      $("missing").querySelector("h2").textContent = unavailable ? label + " draft unavailable" : "Draft set unavailable";
      $("missing").querySelector("p").textContent = unavailable ?
        "This link doesn’t match an available channel. Choose another set or start a new one." :
        "This link doesn’t match an available draft set. Choose another set or research run.";
    }
    $("desk").hidden = false;
    $("loading").hidden = true;
    $("empty").hidden = !empty;
    $("missing").hidden = !missing;
    $("pickers").hidden = !data.runs.length;
    $("hold").hidden = !held;
    $("compose").hidden = empty || held || missing || Boolean(set);
    $("workspace").hidden = empty || held || missing || !set;
    reminders();
    showEdition(empty || held || missing ? null : edition());
    $("attribution").textContent = data.attribution || "Syscoin Studio";
    protectEdits(set);
    if ($("compose").hidden) {
      $("edition").replaceChildren();
      signatures.delete("edition");
      $("create").disabled = true;
    }
    if ($("workspace").hidden) {
      if (!editing) clearDraft();
      $("queue").replaceChildren();
      $("progress").replaceChildren();
      signatures.delete("queue");
      signatures.delete("progress");
      if (held) {
        $("brief-title").textContent = "";
        $("hold-reason").textContent = run()?.reason || set?.error || "The source is unavailable or changed. Choose a different run.";
      }
      if (!$("compose").hidden) compose();
    } else {
      renderSet(set);
    }
    pickers();
  }

  function renderSet(set) {
    const pendingSet = active.includes(set.status);
    const failed = set.status === "failed";
    const cancelled = set.status === "cancelled";
    const changedProvider = providerChanged(set);
    const hideDrafts = cancelled || Boolean(editing?.nodes) || (failed && !set.pieces.length);
    $("progress").hidden = !(pendingSet || failed || cancelled || changedProvider || set.unknown_usage);
    update("progress", [set.id, set.status, set.progress, set.error, set.can_retry, set.unknown_usage, online, changedProvider, Boolean(editing)], host => {
      if (set.unknown_usage && (set.unknown_usage > 1 || !set.error?.includes("unknown token usage"))) {
        const count = set.unknown_usage;
        host.append(node("p", "Token usage is unknown for " + count +
          (count === 1 ? " earlier request." : " earlier requests.") + " The call count includes " +
          (count === 1 ? "it." : "them."), "warning"));
      }
      if (changedProvider && !cancelled) {
        const provider = set.provider === "codex" ? "Codex" : "the OpenAI API";
        host.append(node("p", "Switch back to " + provider + " to edit or retry this set. Existing approvals are unchanged.", "warning"));
      }
      if (pendingSet) {
        host.append(node("i", "", "busy"), node("p", set.progress || stages[set.status]), cancelButton());
      } else if (failed) {
        host.append(node("p", set.error || "The team could not complete this draft set.", "warning"));
        if (online && !changedProvider && set.can_retry !== false) host.append(button("Try again", "secondary", () => mutate("retry")));
        host.append(cancelButton());
      } else if (cancelled) {
        host.append(node("p", "This set was cancelled. Start a new set to prepare fresh drafts."));
      }
    });
    const piece = pieceFor(channel);
    const editable = !changedProvider && reviewable.includes(set.status) && ["review", "revise", "approved"].includes(piece?.status);
    $("detail").hidden = hideDrafts;
    if (editing?.nodes) {
      $("queue").hidden = true;
      $("queue").replaceChildren();
      signatures.delete("queue");
      return;
    }
    if (editing) {
      // Never apply an open editor to a newer version a second reviewer may have changed.
      const changed = editing.piece.revision !== piece.revision || editing.piece.status !== piece.status ||
        editing.byline !== savedKey(set, channel);
      $("save").disabled = changed || !editable || !online;
      $("stale").hidden = !$("save").disabled;
      $("stale").textContent = changed ? "This draft changed elsewhere. Discard your edits to load the latest version." :
        !online ? "Your edits are kept in this tab. Reconnect to save." :
        changedProvider ? "Your edits are kept in this tab. Switch back to the original provider to save." :
        failed ? "Your edits are kept in this tab. Saving is paused because a check failed." :
        "You can save these edits once the current checks finish.";
    } else {
      update("detail", [set.id, channel, piece, savedKey(set, channel), set.status, changedProvider, hideDrafts, set.evidence, set.sources, data.attribution, online], host => {
        clearArt();
        if (hideDrafts) return;
        if (!piece) {
          const waiting = node("div", "", "notice");
          waiting.append(node("h2", spec(channel)?.label || "Draft"), node("p", failed ?
            "Work stopped before this draft was ready." : "Your draft will appear here as soon as it is ready."));
          host.append(waiting);
          return;
        }
        detail(host, piece, editable);
      });
    }
    $("queue").hidden = hideDrafts;
    update("queue", [set.id, channel, set.channels, set.status, set.pieces?.map(p => p.status), Boolean(editing), online], host => {
      if (hideDrafts) return;
      const count = set.pieces.filter(p => p.status === "approved").length;
      const head = node("div", "", "queue-head");
      head.append(node("h2", "Drafts"), node("span", count + " of " + set.channels.length + " approved"));
      const rows = node("div", "", "rows");
      for (const id of set.channels) {
        const row = button("", "row", () => {
          channel = id;
          render();
          $("detail").focus({ preventScroll: true });
        });
        const status = pieceFor(id)?.status || (pendingSet ? "queued" : set.status);
        const text = node("span"), badge = node("small", pieceStage(status));
        badge.dataset.state = status;
        text.append(node("strong", spec(id)?.label || id), badge);
        row.append(icon(id), text);
        row.setAttribute("aria-pressed", String(id === channel));
        row.disabled = Boolean(editing);
        rows.append(row);
      }
      host.append(head, rows);
      if (set.status === "review" && !editing && online) host.append(cancelButton());
      const selected = rows.querySelector('[aria-pressed="true"]');
      if (selected && rows.scrollWidth > rows.clientWidth) rows.scrollLeft = selected.offsetLeft - rows.offsetLeft;
    });
  }
  function cancelButton() {
    const cancel = button("Cancel set", "subtle", () => {
      if (confirm("Cancel this whole set? Its drafts will no longer be available for review or export.")) mutate("cancel");
    });
    cancel.disabled = !online || Boolean(editing);
    return cancel;
  }
  function detail(host, piece, editable) {
    const header = node("div", "", "review-head"), badge = node("span", pieceStage(piece.status), "badge");
    badge.dataset.state = piece.status;
    header.append(icon(channel), node("h2", spec(channel)?.label || channel), badge);
    const body = node("div", "", "review-body"), copy = node("div", "", "copy");
    if (piece.slides.length) {
      copy.append(button("Preview " + piece.slides.length + " slides ↓", "subtle preview-link", () => {
        $("art").focus();
        $("art").scrollIntoView({ block: "start" });
      }));
    }
    copy.append(node("p", piece.text, "preview"));
    const actions = node("div", "", "actions");
    actions.append(savedByline(campaign(), channel));
    if (piece.status === "approved") {
      for (const [label, format] of [["Copy text", "copy"], ["Download .txt", "file"]]) {
        const action = button(label, format === "copy" ? "primary" : "secondary", () => exportText(piece, format));
        action.disabled = !canExport(piece);
        actions.append(action);
      }
    }
    const failed = campaign().status === "failed";
    const approvable = piece.status === "review" && (reviewable.includes(campaign().status) || failed);
    if (approvable && online) {
      actions.append(button("Approve draft", "primary", () => mutate("approve", { channel, revision: piece.revision })));
    }
    if (editable && online) {
      actions.append(button("Edit draft", piece.status === "revise" ? "primary" : "secondary", () => edit(piece)));
    }
    copy.append(actions);
    if (approvable) copy.append(node("p", "Approval unlocks local export for this draft.", "muted"));
    else if (!editable && !providerChanged(campaign()) && piece.status !== "approved") copy.append(node("p", failed ?
      "This draft still needs a passing check. Editing opens once the set finishes." :
      "Review opens when all drafts have been checked.", "muted"));
    body.append(copy, citations(piece, false));
    host.append(header, body);

    if (channel === "instagram" && piece.slides?.length) {
      const set = campaign();
      const art = $("art");
      art.hidden = false;
      if (window.StudioMediaArt?.mount) {
        disposeArt = window.StudioMediaArt.mount(art, piece, {
          campaign: set, byline: set.bylines?.instagram, attribution: data.attribution, canExport: canExport(piece),
          verifyExport: () => verifyExport(set.id, piece),
        });
      } else {
        art.append(node("p", "Image preview unavailable. Reload the page to try again.", "warning"));
        piece.slides.forEach(slide => art.append(node("h3", slide.title), node("p", slide.body)));
      }
      art.append(button("Back to draft ↑", "subtle preview-link", () => {
        host.focus();
        host.scrollIntoView({ block: "start" });
      }));
    }
  }
  function sourceLink(url, label) {
    try {
      const link = new URL(url);
      if (link.protocol === "https:" && !link.username && !link.password) {
        const el = node("a", label + " ↗");
        el.href = link.href;
        el.target = "_blank";
        el.rel = "noopener noreferrer";
        return el;
      }
    } catch { /* Keep the quoted passage available when its link is missing. */ }
    return node("span", "Source link unavailable", "muted");
  }
  function choice(name, value, selected, one = false) {
    const input = node("input");
    input.type = one ? "radio" : "checkbox";
    input.name = name;
    input.value = value;
    input.checked = selected.includes(value);
    return input;
  }
  function citations(piece, editMode) {
    const panel = node("aside", "", "checks");
    if (piece.review) {
      panel.append(node("h3", "Independent AI check"), node("p", piece.review, piece.status === "revise" ? "warning" : "muted"));
    }
    const group = node("fieldset");
    group.append(node("legend", editMode ? "Supporting evidence" : "Cited evidence"));
    if (editMode) group.append(node("p", channel === "x" ? "Select one passage." : "Select up to five passages, including any used on slides.", "muted"));
    campaign().evidence.forEach((item, index) => {
      const selected = piece.evidence_ids.includes(item.id);
      if (!selected && !editMode) return;
      const source = campaign().sources.find(s => s.id === item.source_id);
      const citation = node(editMode ? "div" : "details", "", "citation");
      const title = node(editMode ? "label" : "summary");
      if (editMode) title.append(choice("refs", item.id, piece.evidence_ids, channel === "x"));
      title.append(node("span", (index + 1) + ". " + (source?.title || item.source_id)));
      citation.append(title, node("blockquote", item.quote));
      if (source?.status) citation.append(node("p", source.status, "muted"));
      citation.append(sourceLink(source?.source_pin || source?.url, "Open source"));
      group.append(citation);
    });
    panel.append(group);
    return panel;
  }

  function field(label, name, value, max, rows) {
    const wrap = node("label", label, "field");
    const control = node(rows ? "textarea" : "input");
    if (rows) control.rows = rows;
    else control.type = "text";
    control.name = name;
    control.required = true;
    control.value = value;
    const count = node("span", "", "counter");
    function validate() {
      const length = Array.from(control.value).length;
      count.textContent = length + " / " + max;
      control.setCustomValidity(length > max ? "Shorten this to " + max + " characters." : "");
    }
    control.oninput = validate;
    validate();
    wrap.append(count, control);
    return wrap;
  }
  function edit(piece) {
    editing = { runId, setId, piece, byline: savedKey(campaign(), channel) };
    clearArt();
    $("detail").querySelector(".badge").textContent = "Editing";
    const form = node("form", "", "review-body"), copy = node("div", "", "copy");
    if (channel !== "x") copy.append(field("Title", "title", piece.title, 100));
    copy.append(field(channel === "instagram" ? "Caption" : "Draft", "body", piece.body, spec(channel).max_chars, 7));
    copy.append(node("p", "Studio adds the project credit and source links automatically.", "muted"));
    piece.slides.forEach((slide, i) => {
      const block = node("div", "", "slide");
      block.append(node("h3", "Slide " + (i + 1)),
        field("Heading", "heading" + i, slide.title, 55),
        field("Slide text", "text" + i, slide.body, 170, 3));
      const refs = node("fieldset");
      refs.append(node("legend", "Evidence for this slide · select one or two"));
      campaign().evidence.forEach((item, j) => {
        const label = node("label");
        label.title = item.quote;
        const input = choice("refs" + i, item.id, slide.evidence_ids);
        input.onchange = () => {
          if (input.checked) Array.from(form.querySelectorAll("[name=refs]")).find(el => el.value === item.id).checked = true;
        };
        label.append(input, String(j + 1));
        refs.append(label);
      });
      block.append(refs);
      copy.append(block);
    });
    const actions = node("div", "", "actions");
    const save = node("button", "Save and recheck", "primary");
    save.type = "submit";
    save.id = "save";
    actions.append(savedByline(campaign(), channel), save, button("Discard edits", "secondary", discardEdits));
    const conflict = node("p", "", "warning");
    conflict.id = "stale";
    conflict.hidden = true;
    copy.append(node("p", "Saving uses " + billing(campaign().provider) +
      " for another independent check and requires a new approval.", "muted"), conflict, actions);
    form.append(copy, citations(piece, true));
    form.onsubmit = async event => {
      event.preventDefault();
      const current = () => online && !saving && !save.disabled && form.isConnected &&
        editing?.piece === piece && editing.setId === setId && piece.channel === channel;
      if (form.inert || !current()) return;
      const fields = new FormData(form);
      const evidence_ids = fields.getAll("refs");
      if (!evidence_ids.length || evidence_ids.length > 5) return say("Select between one and five evidence passages.", true);
      const slides = piece.slides.map((slide, i) => ({
        title: fields.get("heading" + i), body: fields.get("text" + i), evidence_ids: fields.getAll("refs" + i),
      }));
      const invalid = slides.findIndex(slide => !slide.evidence_ids.length || slide.evidence_ids.length > 2 ||
        slide.evidence_ids.some(id => !evidence_ids.includes(id)));
      if (invalid >= 0) return say("Choose one or two of the selected passages for slide " + (invalid + 1) + ".", true);
      // A concurrent reviewer may have approved or edited this channel since the last poll.
      form.inert = true;
      try {
        if (!await refresh() || !current()) return;
        await mutate("edit", { channel, revision: piece.revision, title: fields.get("title") || "", body: fields.get("body"), evidence_ids, slides });
      } finally { form.inert = false; }
    };
    $("detail").querySelector(".review-body").replaceWith(form);
    render();
    form.querySelector("input, textarea").focus();
  }

  async function request(path, controller, payload) {
    const timeout = setTimeout(() => controller.abort(), 15000);
    try {
      const response = await fetch(path, {
        method: payload ? "POST" : "GET",
        credentials: "same-origin", cache: "no-store", redirect: "error",
        signal: controller.signal,
        ...(payload ? { headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) } : {}),
      });
      const result = await response.json();
      if (!response.ok) {
        const error = new Error(result.error || "Studio could not complete the request.");
        error.status = response.status;
        throw error;
      }
      return result;
    } finally { clearTimeout(timeout); }
  }
  function schedule() {
    clearTimeout(timer);
    if (!document.hidden && !saving) {
      const working = data && active.includes(campaign()?.status);
      timer = setTimeout(refresh, working ? 2200 : online ? 15000 : 6000);
    }
  }
  function connection(ready) {
    online = ready;
    $("connection").textContent = ready ? "Live" : "Retry";
    $("refresh").classList.toggle("live", ready);
    $("offline").hidden = ready;
  }
  async function refresh() {
    if (saving) return false;
    clearTimeout(timer);
    pending?.abort();
    const controller = pending = new AbortController();
    const query = new URLSearchParams();
    if (runId) query.set("run", runId);
    if (hasSetId()) query.set("set", setId);
    const path = "/api/outreach" + (query.size ? "?" + query : "");
    let invalidLink = false;
    const result = await request(path, controller).catch(error => {
      invalidLink = error.status === 400;
      return null;
    });
    if (pending !== controller) return false;
    pending = null;
    connection(Boolean(result));
    if (result) data = result;
    else {
      $("loading").hidden = true;
      $("offline").textContent = invalidLink ? "This research or draft link is invalid. " :
        "Couldn’t refresh the desk. Retrying automatically. ";
      if (!data && query.size) {
        const link = node("a", "See all research");
        link.href = "/outreach/";
        $("offline").append(link);
      }
    }
    if (data) render();
    if (!invalidLink) schedule();
    return online;
  }
  async function mutate(action, values = {}) {
    if (!online || saving) return;
    if ((action === "edit" || action === "retry") && (!campaign() || providerChanged(campaign()))) return;
    saving = true;
    pending?.abort();
    pending = null;
    clearTimeout(timer);
    $("desk").inert = true;
    $("connection").textContent = "Saving";
    const create = action === "create";
    try {
      const result = await request(create ? "/api/outreach" : "/api/outreach/update",
        new AbortController(), create ? values : { id: setId, action, ...values });
      if (create) {
        if (sets().some(item => item.id === result.id)) say("Opened the existing set for these channels.");
        setId = result.id;
        if (!values.channels.includes(channel)) channel = null;
      }
      if (action === "edit") {
        clearDraft();
        say("Saved. The independent check is queued.");
      }
      if (action === "approve") say("Approved for local export.");
    } catch (error) {
      say(error.name === "AbortError" ? "Studio didn’t confirm that change. Checking the latest state." : error.message, true);
    } finally {
      saving = false;
      try {
        if (await refresh() && create && campaign()) $("workspace").scrollIntoView({ block: "nearest" });
      }
      finally { $("desk").inert = false; }
    }
  }

  // Re-read both the hold and the exact approved revision immediately before each manual export.
  async function verifyExport(id, piece) {
    const source = JSON.stringify([editionId, edition()]);
    if (saving || editing || !(await refresh())) return false;
    const latest = pieceFor(channel);
    return id === setId && source === JSON.stringify([editionId, edition()]) &&
      !editing && canExport(latest) && latest.channel === piece.channel &&
      latest.revision === piece.revision && latest.text === piece.text;
  }
  async function exportText(piece, format) {
    if (!(await verifyExport(setId, piece))) {
      say("Couldn’t confirm approval for this version. Check the current draft before exporting.", true);
      return;
    }
    if (format === "copy") {
      try {
        await navigator.clipboard.writeText(piece.text);
        say("Copied the approved text, credit and sources.");
      } catch {
        say("Clipboard unavailable. Use Download .txt to save this draft.", true);
      }
    } else {
      const link = node("a");
      link.download = "syscoin-" + channel + "-v" + piece.revision + ".txt";
      link.href = URL.createObjectURL(new Blob([piece.text], { type: "text/plain;charset=utf-8" }));
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 30000);
    }
  }

  $("discard-paused").onclick = discardEdits;
  $("run").onchange = event => {
    if (editing || saving) return;
    runId = event.target.value;
    editionId = null;
    setId = authorId ? "new" : null;
    channel = null;
    chosen = [];
    signatures.delete("channels");
    clearDraft();
    data = null;
    $("desk").hidden = true;
    $("loading").hidden = false;
    refresh();
  };
  $("campaign").onchange = event => chooseSet(event.target.value);
  $("edition").onchange = event => {
    if (saving || editing || $("compose").hidden || $("compose").inert) return;
    editionId = event.target.value;
    render();
  };
  $("new").onclick = () => chooseSet("new", !$("missing").hidden && spec(channel) ? channel : null);
  function selectAuthor() {
    if (saving || editing || $("compose").hidden) return;
    authorId = $("contributor").selectedIndex < 0 ? "invalid" : $("contributor").value;
    acceptedAuthor = authorKey(contributor()) || null;
    signatures.delete("channels");
    render();
  }
  $("contributor").onchange = selectAuthor;
  $("accept-author").onclick = selectAuthor;
  $("channels").onchange = () => {
    setId = "new";
    chosen = selection();
    if (!chosen.includes(channel)) channel = chosen.length === 1 ? chosen[0] : null;
    updateBrief();
    pickers();
  };
  // A poll can change Open to Prepare while a key or pointer is still held down.
  function orderSignature() {
    return JSON.stringify([runId, editionId, edition(), authorId, authorKey(contributor()), $("create").dataset.reopen, data.model_provider, data.model_available,
      selection().map(id => [id, spec(id)?.profile])]);
  }
  $("create").onpointerdown = () => { pressedOrder = orderSignature(); };
  $("channels").onkeydown = event => {
    if (event.key === "Enter") event.preventDefault();
  };
  $("create").onkeydown = event => {
    if (!event.repeat && (event.key === " " || event.key === "Enter")) pressedOrder = orderSignature();
  };
  $("compose").onsubmit = async event => {
    event.preventDefault();
    const pressed = pressedOrder;
    pressedOrder = null;
    if (event.submitter !== $("create") || $("create").disabled || editing || saving || $("compose").hidden || $("compose").inert) return;
    if ((pressed && pressed !== orderSignature()) || $("edition").value !== (editionId || "") ||
        (editionId && !edition()) || $("contributor").selectedIndex < 0 ||
        $("contributor").value !== authorId || !authorReady()) {
      say("Draft options changed. Review the author and cost before continuing.", true);
      return;
    }
    const existing = $("create").dataset.reopen;
    if (existing) return chooseSet(existing, channel);
    const payload = { run_id: runId, channels: selection() };
    if (editionId) payload.edition_id = editionId;
    if (!authorId && !editionId) return mutate("create", payload);
    // Recheck the exact edition and contributor before commissioning work.
    const before = orderSignature();
    $("compose").inert = true;
    try {
      if (!await refresh() || $("compose").hidden || $("create").disabled || !authorReady() ||
          before !== orderSignature()) return say("Draft options changed. Check the author and channels before continuing.", true);
      if (!authorId) return await mutate("create", payload);
      const author = contributor();
      if (!author || !payload.channels.every(id => author.channels.includes(id))) return;
      await mutate("create", { ...payload, contributor_id: author.id, contributor_version: author.version });
    } finally { $("compose").inert = false; }
  };
  $("refresh").onclick = refresh;
  document.addEventListener("visibilitychange", () => {
    clearTimeout(timer);
    if (!document.hidden) refresh();
  });
  document.addEventListener("click", event => {
    if (!event.target.closest(".more")) document.querySelector(".more").open = false;
  });
  window.addEventListener("beforeunload", event => {
    if (editing) {
      event.preventDefault();
      event.returnValue = "";
    }
  });
  refresh();
})();
