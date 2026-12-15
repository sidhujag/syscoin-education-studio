"use strict";

const get = id => document.getElementById(id);
const number = new Intl.NumberFormat("en-US");
const stamp = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
const clock = new Intl.DateTimeFormat("en-US", { hour: "numeric", minute: "2-digit", second: "2-digit" });
const form = get("run-form");
const signatures = new Map();
const drafts = new Map();
const steering = new Set();
let snapshot = { runs: [], tasks: [], events: [], sources: [], config: {} };
let activeRunId = requestedRun();
let activeTaskId = null;
let filter = "all";
let showAll = false;
let lastRefresh;
let pendingRead;
let nextUpdate;
let submitting = false;
const pendingRequests = new Map();
let instantQuestion;
let online = false;

function requestedRun() {
  const id = new URLSearchParams(location.search).get("run");
  return id && /^[0-9a-f]{32}$/.test(id) ? id : null;
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function setText(id, content) {
  const node = get(id);
  if (node.textContent !== String(content)) node.textContent = content;
}

function message(id, text = "") {
  setText(id, text);
  get(id).hidden = !text;
}

// Keep the live regions small. Editing controls stay outside all replaceable blocks.
function block(id, values, draw) {
  const key = JSON.stringify(values);
  if (signatures.get(id) === key) return;
  const host = get(id);
  const focused = host.contains(document.activeElement) && document.activeElement.dataset.key;
  const opened = new Set([...host.querySelectorAll("details[open]")].map(node => node.dataset.key));
  const top = host.scrollTop;
  draw(host);
  signatures.set(id, key);
  if (opened.size || focused) {
    for (const node of host.querySelectorAll("[data-key]")) {
      if (node.tagName === "DETAILS" && opened.has(node.dataset.key)) node.open = true;
      if (focused === node.dataset.key) node.focus({ preventScroll: true });
    }
  }
  host.scrollTop = top;
}

function link(path, label, className) {
  const node = element("a", className, label);
  node.href = path;
  node.dataset.key = path + label;
  return node;
}

function runLink(id, label, className) {
  const node = link("/?run=" + encodeURIComponent(id), label, className);
  node.dataset.run = id;
  return node;
}

function sourceLink(raw, label) {
  try {
    const url = new URL(raw);
    if (!["https:", "http:"].includes(url.protocol)) return null;
    const node = link(url.href, label || url.hostname);
    node.target = "_blank";
    node.rel = "noopener noreferrer";
    return node;
  } catch {
    return null;
  }
}

function linkedText(content, className = "result-copy") {
  const node = element("pre", className);
  let offset = 0;
  for (const match of content.matchAll(/https?:\/\/[^\s<>"')\]}]+/g)) {
    const token = match[0].replace(/[.,;:]+$/, "");
    const url = sourceLink(token, className === "quick-copy" ? "Source ↗" : token);
    if (!url) continue;
    node.append(content.slice(offset, match.index), url);
    offset = match.index + token.length;
  }
  node.append(content.slice(offset));
  return node;
}

function disclosure(key, title) {
  const node = element("details", "fold");
  node.dataset.key = key;
  const summary = element("summary", "", title);
  summary.dataset.key = key + "-toggle";
  node.append(summary);
  return node;
}

function date(value) {
  if (!value) return null;
  const d = new Date(typeof value === "number" && value < 1e11 ? value * 1000 : value);
  return Number.isFinite(d.getTime()) ? d : null;
}

function when(value, formatter = stamp) {
  const d = date(value);
  return d ? formatter.format(d) : "";
}

function plural(value, singular, multiple = singular + "s") {
  return number.format(value) + " " + (value === 1 ? singular : multiple);
}

function human(value) {
  const label = (value || "").replace(/[_-]/g, " ");
  return label.charAt(0).toUpperCase() + label.slice(1);
}

function list(parts) {
  return parts.filter(Boolean).join(" · ");
}

function isInvestigation(run) {
  return run.presentation_format === "investigation";
}

function active(run) {
  return run.status === "queued" || run.status === "running";
}

function eligible(run) {
  if (run.archive_notice || run.mode !== "openai" || !run.result || run.outreach_eligible !== true) return false;
  return isInvestigation(run) ? run.status === "answered"
    : run.status === "done" && run.editorial?.decision === "release";
}

function outreachLink(run) {
  return link("/outreach/?run=" + encodeURIComponent(run.id), "Prepare outreach →", "outreach-link");
}

function publicReference(source, run) {
  const { title, url } = source;
  if (typeof title !== "string" || !title.trim() || title.length > 220 ||
      title.trim() === source.id || title.trim() === run.topic ||
      /(?:https?:|file:|\/Users\/|\/home\/|\.studio\/|[<>])/i.test(title) ||
      typeof url !== "string" || url.length > 650 || !/^https:\/\//i.test(url) || /[\s\\<>?]/.test(url)) return null;
  try {
    const link = new URL(url);
    const host = link.hostname.replace(/\.$/, "");
    const publicText = title + " " + decodeURIComponent(url);
    if (link.username || link.password || link.port || link.search || host === location.hostname ||
        !/^(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,63}$/.test(host) ||
        /\.(?:localhost|local|internal|localdomain|lan|home|test|invalid|arpa|onion)$/.test(host) ||
        /[@\\\x00-\x1f\x7f-\x9f\u2028-\u202e\u2066-\u2069]/.test(publicText) || publicText.includes(run.id)) return null;
    return { title: title.trim(), url: link.href };
  } catch {
    return null;
  }
}

function sourceNotes(run) {
  if (!run || !isInvestigation(run) || !eligible(run) || run.editorial?.decision === "withheld") return "";
  const result = run.result;
  if (result.reviewed !== true || (result.outcome !== undefined && result.outcome !== "supported") ||
      result.reviews?.some(review => review.verdict !== "approve")) return "";
  // Only approved citations from this answer belong here. The workspace library,
  // question, draft, quoted extracts, internal IDs and run URL stay in Studio.
  const cited = new Set((result.steps || []).flatMap(step => step.evidence_ids || []));
  const sources = new Map((result.sources || []).map(source => [source.id, source]));
  const references = new Map(), resolved = new Set();
  if (!cited.size || !sources.size || sources.size !== result.sources.length) return "";
  for (const evidence of result.evidence || []) {
    if (!cited.has(evidence.id)) continue;
    if (resolved.has(evidence.id)) return "";
    const source = sources.get(evidence.source_id);
    const reference = source && publicReference(source, run);
    if (!reference) return "";
    references.set(reference.url, reference.title);
    resolved.add(evidence.id);
  }
  if (resolved.size !== cited.size) return "";
  return ["Sources from Syscoin Studio", ...[...references].map(([url, name]) => name + "\n" + url)].join("\n\n");
}

async function copySources(button, id, notes) {
  if (!online || button.disabled || activeRunId !== id) return;
  button.disabled = true;
  button.setAttribute("aria-busy", "true");
  try {
    // A hold can be placed after the evidence was opened. Force a fresh
    // selected-run read, and leave the clipboard alone on any change.
    const refreshed = await refresh(true);
    if (activeRunId !== id) return;
    if (!refreshed || !online) return copyMessage("Couldn’t verify these sources. Try again when connected.");
    const current = snapshot.runs.find(row => row.id === id);
    if (!button.isConnected || sourceNotes(current) !== notes) {
      return copyMessage("The review or sources changed. Nothing was copied.");
    }
    await navigator.clipboard.writeText(notes);
    copyMessage("Sources copied with credit to Syscoin Studio.");
  } catch {
    copyMessage("Clipboard unavailable. Use the links in Evidence.");
  } finally {
    button.removeAttribute("aria-busy");
    button.disabled = !online;
  }
}

function providerName(provider) {
  return provider === "codex" ? "Codex plan" : "OpenAI API";
}

function mode(run) {
  return run.mode === "demo" ? "Local demo" : providerName(run.model_provider);
}

function modelLabel(model) {
  return ({ "codex-default": "Codex default", local: "Local step" })[model] || model;
}

function renderConfig() {
  const cfg = snapshot.config;
  const choice = get("format").value;
  const live = choice !== "demo";
  const research = choice === "investigation";
  const codex = cfg.model_provider === "codex";
  const provider = cfg.provider_status || {};
  const configured = cfg.openai_available === true;
  const checking = provider.auth === "checking";
  const count = get("count");
  count.min = research ? 2 : 1;
  count.max = research ? 12 : cfg.max_assignments || 120;
  get("topic").maxLength = research ? 2000 : 240;
  setText("send-label", submitting ? "Starting…" : research ? "Ask" : live ? "Create" : "Try demo");
  get("submit-run").disabled = submitting || !online || (choice === "lesson" && !configured);
  get("deeper").hidden = !research || !configured;
  get("deeper").disabled = get("deeper").hidden || submitting || !online;
  get("dismiss").disabled = submitting;
  const allowance = codex ? "your Codex plan" : "OpenAI API credits";
  get("deeper").title = "Starts a live investigation using " + allowance + ".";
  let hint = live ? "Uses " + allowance + "." : "Uses local examples. No model calls.";
  if (research) hint = "Instant network and project updates. Other questions use " + allowance + ".";
  if (live && !configured) hint = (research ? "Network and project updates are available. " : "")
    + (codex ? "Sign in to Codex on this Mac" : "Configure an OpenAI API key") + " for live research.";
  if (live && checking) hint = provider.reason || "Checking the local Codex allowance.";
  else if (live && configured && provider.available === false) hint += " " + (provider.reason || "The provider is busy.") + " New work will queue.";
  if (!lastRefresh) hint = "Checking live research availability…";
  get("mode-hint").classList.toggle("warning", Boolean(lastRefresh) && choice === "lesson" && !configured && !checking);
  setText("mode-hint", hint);
  const tiers = Object.entries(cfg.models || {}).map(([tier, model]) => human(tier) + " — " + modelLabel(model));
  setText("model-tiers", live ? list(tiers) : "This example runs locally.");
}

function renderSummary() {
  const health = snapshot.health || {};
  const attention = snapshot.attention;
  const work = snapshot.runs.filter(active);
  const paused = work.filter(run => run.paused_for_provider).length;
  const running = work.filter(run => !run.paused_for_provider && run.status === "running" && run.running !== 0).length;
  const waiting = work.length - running - paused;
  const busy = health.outreach?.active;
  const activity = [];
  if (running) activity.push(plural(running, "run") + " in progress");
  if (waiting) activity.push(plural(waiting, "run") + " queued");
  if (paused) activity.push(plural(paused, "run") + " paused");
  if (!work.length && health.active_runs) activity.push("Updating active work…");
  if (busy) activity.push(plural(busy, "outreach job"));
  if (health.docs?.checking) activity.push("Checking docs");
  get("signal").classList.toggle("busy", Boolean(running || busy || health.docs?.checking));
  setText("now-status", list(activity) || (snapshot.health ? "No research in progress" : "No active runs in recent work"));
  const next = date(health.next_check);
  const today = next?.toDateString() === new Date().toDateString();
  const checkTime = today ? next.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" }) : when(next);
  setText("schedule", list([
    health.desks != null && plural(health.desks, "desk"),
    next && (next > new Date() ? "Next check " + checkTime : "Desk check due"),
  ]));
  message("studio-warning", list([health.ready === false && "Studio service needs attention.", health.docs?.problem]));
  const open = attention?.open;
  const unread = attention?.unread;
  setText("inbox-title", open ? plural(open, "open inbox item") : open === 0 && !unread ? "Inbox clear" : "Owner inbox");
  setText("inbox-count", unread ? number.format(unread) + " new" : "");
  const review = health.outreach?.review;
  setText("outreach-title", review ? plural(review, "outreach set") : "Outreach sets");
  setText("outreach-count", review ? "Review" : review === 0 ? "None to review" : "");
  get("outreach-count").classList.toggle("quiet", !review);
}

function renderGallery() {
  const recent = snapshot.runs.filter(run => /^[a-f0-9]{32}$/.test(run.id)
    && !isInvestigation(run) && eligible(run))
    .sort((a, b) => date(b.updated_at) - date(a.updated_at)).slice(0, 6)
    .map(run => ({ id: run.id, title: title(run), video: run.media?.status === "ready",
      desk: run.persona?.name || "Studio", date: when(run.created_at) }));
  block("studio-episodes", recent, host => {
    host.hidden = !recent.length;
    host.replaceChildren();
    if (!recent.length) return;
    const grid = element("div", "source-list");
    for (const episode of recent) {
      const card = element("article");
      const path = "/runs/" + episode.id;
      const edition = recent.filter(item => item.desk === episode.desk && item.title === episode.title
        && item.date === episode.date);
      const label = list([episode.desk, episode.date,
        edition.length > 1 && "Cut " + (edition.length - edition.indexOf(episode))]);
      card.append(element("p", "meta", label), link(path + "/episode/", episode.title + " ↗"));
      const actions = element("div", "actions");
      if (episode.video) actions.append(link(path + "/video.mp4", "Watch video ↗"));
      actions.append(runLink(episode.id, "Review & sources"));
      card.append(actions);
      grid.append(card);
    }
    host.append(element("h3", "overline", "Recent releases"), grid);
  });
}

function renderHealth() {
  const { config, health, runs } = snapshot;
  const provider = config.provider_status || {};
  const slots = health?.workers ?? config.workers;
  const general = config.pool?.roles?.general;
  setText("worker-cap", list([
    slots && plural(slots, "worker slot"),
    general?.profiles && config.model_provider !== "codex" && plural(general.available, "available API slot"),
    general?.cooling_groups && "Provider cooldown active",
  ]));
  const sum = key => runs.reduce((total, run) => total + (run[key] || 0), 0);
  setText("metrics", "In this view, " + list([plural(runs.length, "run"), plural(sum("total"), "assignment"),
    number.format(sum("done")) + " complete", number.format(sum("failed")) + " failed"]));
  const status = provider.reason || (!config.openai_available ? "Setup needed" : provider.available === false ? "Busy" : "Available");
  setText("provider-status", list([providerName(config.model_provider), status]));
  const windows = (provider.windows || []).map(w => {
    const label = w.minutes === 10080 ? "Weekly" : w.minutes === 300 ? "5-hour" : w.minutes + "-minute";
    return list([label + " allowance " + (100 - w.used_percent) + "% left", w.resets_at && "Resets " + when(w.resets_at)]);
  });
  setText("codex-allowance", windows.join("\n"));
  const docs = health?.docs;
  setText("doc-status", list([
    docs?.enabled === false && "Automatic checks off",
    docs?.problem || (docs?.checking ? "Checking for changes…" : docs?.checked ? "Last checked " + when(docs.checked) : "No recent check recorded"),
  ]));
  setText("revision", docs?.revision ? "Revision " + docs.revision : "");
  block("source-list", snapshot.sources, host => {
    const links = snapshot.sources.map(source => sourceLink(source.source_pin || source.url, source.title + " ↗")).filter(Boolean);
    host.replaceChildren(...(links.length ? links : [element("p", "empty", "No research sources are available.")]));
  });
}

// A gap in the samples breaks the line. Do not plot missing heights as zero.
function heightChart(check) {
  const samples = check.history || [];
  const heights = samples.map(sample => sample.head).filter(Number.isFinite);
  if (heights.length < 2) return null;
  const min = Math.min(...heights);
  const range = Math.max(...heights) - min;
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 90 30");
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", "Recent block heights, " + heights.join(", "));
  const path = document.createElementNS(svg.namespaceURI, "path");
  const segments = samples.map(({ head }, i) => {
    if (!Number.isFinite(head)) return "";
    const x = 2 + 86 * i / (samples.length - 1);
    const y = range ? 27 - 24 * (head - min) / range : 15;
    return (Number.isFinite(samples[i - 1]?.head) ? "L" : "M") + x + "," + y;
  });
  path.setAttribute("d", segments.join(""));
  svg.append(path);
  return svg;
}

function renderNetwork(ops) {
  setText("network-when", ops?.checked_at ? "Checked " + when(ops.checked_at) : "");
  block("network-summary", ops, host => {
    const head = ops?.checks?.find(check => check.id === "zksys_head");
    const title = ops?.summary || (ops?.enabled ? "Waiting for the first check" : "Monitoring unavailable");
    const summary = element("span");
    for (const phrase of title.split(" · ")) {
      if (summary.childNodes.length) summary.append(" · ");
      const warning = /\bpaused\b|regressed|warning|unavailable|stale/.test(phrase);
      summary.append(element("span", warning ? "caution" : "", phrase));
    }
    host.replaceChildren(summary);
    if (Number.isFinite(head?.head)) {
      const chart = heightChart(head);
      const metric = element("span", "head-height", "zkSYS #" + number.format(head.head));
      metric.dataset.state = head.status;
      metric.title = head.label + " · " + head.detail;
      if (chart) metric.prepend(chart);
      host.append(metric);
    }
  });
  block("network-details", ops, host => {
    host.replaceChildren();
    if (!ops?.enabled) {
      host.append(element("p", "empty", "No live network observations are available."));
      return;
    }
    const priority = check => {
      if (check.status === "warning") return 0;
      if (check.source === "operator-health.json") return 3;
      return ["unavailable", "stale"].includes(check.status) ? 1 : 2;
    };
    const checks = [...(ops?.checks || [])].sort((left, right) => priority(left) - priority(right));
    for (const check of checks) {
      const item = element("div", "observation");
      const status = element("span", "state", human(check.status));
      status.dataset.state = check.status;
      const heading = element("div", "section-heading");
      heading.append(element("h3", "", check.label), status);
      item.append(heading, element("p", "", check.detail));
      const source = check.source === "operator-health.json" ? "Local operator report" : check.source;
      item.append(element("p", "meta", list([source, when(check.observed_at)])));
      if (check.deployment && check.pause_controls) {
        const pin = sourceLink(check.source_pin, check.deployment + " controls on chain " + check.chain_id + " ↗");
        const scope = element("p", "meta");
        if (pin) scope.append(pin, " · ");
        scope.append("Pause flags alone cannot confirm transfer delivery or operator health.");
        item.append(scope);
      }
      host.append(item);
    }
    if (!host.childElementCount) host.append(element("p", "empty", "No network observations are available."));
  });
}

function feedLabel(item) {
  const kind = { open: "Open PR", merged: "Merged PR", release: "Release" }[item.kind];
  return list([item.project || item.repo, item.upstream && "Upstream", kind, item.stale && "Stale"]);
}

function renderFeed(feed) {
  const items = feed?.items || [];
  const off = (feed?.enabled ?? snapshot.operations?.enabled) === false;
  const status = off ? "Monitoring off" : feed?.status === "partial" ? "Partial" : (feed?.stale || feed?.status === "stale") && "Stale";
  setText("feed-when", list([status, feed?.last_checked && "Checked " + when(feed.last_checked)]));
  const first = items.find(item => !item.upstream && !item.stale) || items.find(item => !item.stale) || items[0];
  block("feed-summary", [first, feed?.status, off], host => {
    host.replaceChildren();
    if (first) {
      const headline = element("span", "headline");
      headline.append(element("span", first.stale || off ? "caution" : "feed-label", feedLabel(first) + "  "), first.title);
      host.append(headline);
    } else host.append(off && feed?.roadmap?.length ? "View documented plans and status" :
      !off && feed?.status === "pending" ? "Waiting for the first check" : "No project activity available");
  });
  block("feed-details", [feed, off], host => {
    host.replaceChildren();
    const coverage = feed?.total && !off ? feed.checked + " of " + feed.total + " fresh GitHub checks" : "";
    host.append(element("p", "meta", list([coverage, feed?.last_success && "Last successful check " + when(feed.last_success),
      !off && feed?.next_due && "Next check " + when(feed.next_due)])));
    if (feed?.problem) host.append(element("p", "warning", feed.problem));
    if (feed?.roadmap?.length) {
      const plans = disclosure("roadmap", "Documented plans and status");
      plans.append(element("p", "meta", list([feed.docs_stale && "Stale documentation", feed.docs_checked && "Checked " + when(feed.docs_checked)])));
      for (const entry of feed.roadmap) {
        const row = element("div", "observation");
        row.append(sourceLink(entry.url, entry.title + " ↗") || element("span", "", entry.title), element("p", "meta", entry.status));
        plans.append(row);
      }
      host.append(plans);
    }
    host.append(element("p", "meta", "A merge or release alone does not confirm network activation."));
    const upstream = disclosure("upstream", "Upstream activity");
    for (const item of items) {
      const row = element("div", "observation");
      row.append(element("p", "meta", list([feedLabel(item), item.repo, when(item.at)])),
        sourceLink(item.url, item.title + " ↗") || element("span", "", item.title));
      (item.upstream ? upstream : host).append(row);
    }
    if (upstream.childElementCount > 1) host.append(upstream);
  });
}

function outcome(run) {
  if (run.archive_notice) return "Historical";
  if (run.paused_for_provider) return "Waiting for " + mode(run);
  if (run.status === "failed") return "Failed";
  if (run.status === "done") {
    return ({
      release: "Reviewed", discard: "Declined", salvage: "Parts kept", revise: "Revision requested", withheld: "On hold",
    })[run.editorial?.decision] || (run.editorial?.status === "pending" ? "In review" : "Draft complete");
  }
  return ({ cancelled: "Stopped", unresolved: "Unresolved" })[run.status] || human(run.status);
}

function title(run) {
  return (!isInvestigation(run) && run.result?.title) || run.topic || "Untitled work";
}

function progressLine(run) {
  const progress = element("progress");
  progress.max = Math.max(1, run.total);
  progress.value = run.done;
  progress.setAttribute("aria-label", "Completed assignments");
  return progress;
}

function taskName(task) {
  return task.title || human(task.role) || "Assignment";
}

function stage(run, tasks) {
  if (run.paused_for_provider) return outcome(run);
  const current = tasks.filter(task => task.status === "running");
  if (current.length) {
    if (current.every(task => task.lease_until && date(task.lease_until) <= new Date())) return "Worker lease expired. Waiting for reassignment.";
    return current.length === 1 ? taskName(current[0]) : plural(current.length, "assignment") + " running";
  }
  const waiting = tasks.filter(task => task.status === "queued");
  if (waiting.length && waiting.every(task => date(task.available_at) > new Date())) {
    const earliest = waiting.sort((a, b) => date(a.available_at) - date(b.available_at))[0];
    return (earliest.attempts ? "Retry" : "Next step") + " scheduled for " + when(earliest.available_at);
  }
  const provider = snapshot.config.provider_status;
  if (run.mode === "openai" && provider?.available === false) return provider.reason || "Waiting for " + mode(run);
  return "Waiting for a worker";
}

function renderWork() {
  const runs = [...snapshot.runs].sort((a, b) => date(b.updated_at) - date(a.updated_at));
  const parents = new Set(runs.map(run => run.editorial_parent).filter(Boolean));
  const work = runs.filter(active);
  const recent = runs.filter(run => !active(run) && !parents.has(run.id)
    && (filter === "all" || (filter === "investigation" ? isInvestigation(run) : eligible(run))));
  const visibleRows = showAll ? recent : recent.slice(0, 5);
  get("active").hidden = work.length === 0;
  get("show-all").hidden = recent.length <= 5;
  setText("show-all", showAll ? "Show less" : "Show all " + number.format(recent.length));
  const rows = (runs, live) => runs.map(run => {
    const tasks = live && snapshot.tasks.filter(task => task.run_id === run.id);
    const description = run.archive_notice || (live ? stage(run, tasks) : run.result?.reviewed === false ? run.result.limit : run.result?.answer);
    const byline = list([
      run.mode === "demo" ? "Local demo" : run.persona?.name || (isInvestigation(run) ? "Research" : "Lesson"),
      run.editorial_parent && "Revision", when(run.updated_at || run.created_at),
    ]);
    return { id: run.id, title: title(run), status: outcome(run), text: description, byline, live, total: run.total,
      done: run.done, eligible: eligible(run), state: run.status };
  });
  function draw(id, rows, empty) {
    block(id, [rows, empty], host => {
      if (!rows.length) {
        host.replaceChildren(element("p", "empty", empty));
        return;
      }
      host.replaceChildren(...rows.map(row => {
        const item = element("div", "work");
        const button = runLink(row.id, "", "open-work");
        const copy = element("span", "work-copy");
        copy.append(element("span", "work-title", row.title));
        if (row.text) copy.append(element("span", "excerpt", row.text));
        copy.append(element("span", "meta", row.byline));
        const status = element("span", "state", row.status);
        status.dataset.state = row.eligible ? "reviewed" : row.state;
        if (row.live) {
          status.append(element("span", "meta", row.done + " of " + row.total + " done"), progressLine(row));
        }
        button.append(copy, status);
        item.append(button);
        if (row.eligible) item.append(outreachLink(row));
        return item;
      }));
    });
  }
  draw("active-list", rows(work, true), "");
  const empty = filter === "reviewed" ? "Reviewed live answers and lessons will appear here."
    : filter === "investigation" ? "No completed investigations yet." : "Your completed work will appear here.";
  draw("run-list", rows(visibleRows, false), empty);
}

function renderAnswer(run) {
  const result = isInvestigation(run) && ["answered", "unresolved"].includes(run.status) && run.result;
  const notes = result && sourceNotes(run);
  block("answer", [run.id, result, run.status, run.archive_notice, notes && [notes, run.updated_at, run.topic]], host => {
    host.replaceChildren();
    if (!result) return;
    const body = element("section", "finding");
    const heading = element("div", "section-heading");
    const disputed = run.status === "unresolved" && result.reviewed === false;
    const conclusion = disputed ? "Changes requested" : run.status === "answered" ? "Answer" : "What we know";
    heading.append(element("h2", "", run.archive_notice ? "Historical answer" : conclusion));
    if (!disputed && !run.archive_notice && result.answer) heading.append(copyButton("answer", result.answer));
    body.append(heading);
    if (run.archive_notice) {
      body.append(element("p", "warning", run.archive_notice));
      const prior = disclosure("historical", "Original explanation");
      prior.append(element("p", "answer-paragraph", result.answer));
      if (result.limit) prior.append(element("p", "answer-paragraph", result.limit));
      body.append(prior);
    } else if (disputed) {
      const objections = (result.reviews || []).filter(review => review.verdict === "revise");
      for (const review of objections) {
        body.append(element("h3", "", human(review.focus)), element("p", "answer-paragraph", review.note));
      }
      if (!objections.length) body.append(element("p", "answer-paragraph", result.limit));
    } else {
      body.append(element("p", "answer-text", result.answer));
      if (result.limit) body.append(element("h3", "", "Limits"), element("p", "answer-paragraph", result.limit));
    }
    if (!run.archive_notice && result.next_check) body.append(element("h3", "", "What to check next"), element("p", "answer-paragraph", result.next_check));
    if (run.status === "unresolved") {
      const refine = element("button", "link-button", "Refine this question →");
      refine.type = "button";
      refine.onclick = () => {
        if (submitting) return;
        const topic = get("topic");
        if (topic.value.trim() && topic.value !== run.topic &&
            !confirm("Replace the unsent question in the dashboard with this one?")) return;
        dismissInstant();
        get("format").value = "investigation";
        get("format").dispatchEvent(new Event("change"));
        topic.value = run.topic;
        visit(null, { focus: true, question: true });
        topic.setSelectionRange(topic.value.length, topic.value.length);
      };
      body.append(refine);
    }
    if (!run.archive_notice && disputed) {
      const draft = disclosure("draft", "Inspect unapproved draft");
      draft.append(element("p", "answer-paragraph", result.answer));
      body.append(draft);
    }

    const cited = new Set((result.steps || []).flatMap(step => step.evidence_ids || []));
    const evidence = (result.evidence || []).filter(record => cited.has(record.id));
    const sources = new Map((result.sources || []).map(source => [source.id, source]));
    const side = element("aside", "receipts");
    const title = element("h2", "", "Evidence");
    if (notes) {
      const top = element("div", "section-heading source-heading");
      const copy = element("button", "link-button", "Copy sources");
      copy.type = "button";
      copy.id = copy.dataset.key = "copy-sources";
      copy.disabled = !online;
      const hint = element("p", "meta source-hint", "Copy public titles and links with credit to Syscoin Studio. Verify the sources and write in your own words.");
      hint.id = "source-hint";
      copy.setAttribute("aria-describedby", hint.id);
      copy.onclick = () => copySources(copy, run.id, notes);
      top.append(title, copy);
      side.append(top, hint);
    } else side.append(title);
    if (!evidence.length) side.append(element("p", "meta", "No source evidence cited."));
    const receipts = new Map();
    for (const [i, record] of evidence.entries()) {
      const source = sources.get(record.source_id);
      const item = disclosure("evidence-" + i, "[" + (i + 1) + "] " + (source?.title || record.source_id || "Source"));
      if (record.finding) item.append(element("p", "", record.finding));
      if (record.quote) item.append(element("blockquote", "", record.quote));
      if (record.passage && record.passage !== record.quote) {
        const passage = disclosure("passage-" + i, "Read in context");
        passage.append(element("p", "", record.passage));
        item.append(passage);
      }
      if (record.caveat) item.append(element("p", "meta", record.caveat));
      if (source) {
        item.append(element("p", "meta", source.status));
        const original = sourceLink(source.url, "Open source ↗");
        const pin = sourceLink(source.source_pin, "Pinned version ↗");
        if (original) item.append(original);
        if (pin) item.append(pin);
      }
      side.append(item);
      receipts.set(record.id, { item, index: i + 1 });
    }
    if (result.steps?.length || result.counterpoint) {
      const details = disclosure("steps", disputed ? "How the draft was developed" : "How the swarm reached this conclusion");
      const steps = element("ol", "steps");
      for (const step of result.steps || []) {
        const row = element("li");
        if (step.kind) row.append(element("span", "meta", human(step.kind)));
        row.append(step.text);
        for (const ref of step.evidence_ids || []) {
          const receipt = receipts.get(ref);
          if (!receipt) continue;
          const button = element("button", "link-button", "[" + receipt.index + "]");
          button.type = "button";
          button.setAttribute("aria-label", "Show evidence " + receipt.index);
          button.addEventListener("click", () => {
            receipt.item.open = true;
            receipt.item.querySelector("summary").focus({ preventScroll: true });
            receipt.item.scrollIntoView({ block: "nearest" });
          });
          row.append(button);
        }
        steps.append(row);
      }
      details.append(steps);
      if (result.counterpoint) details.append(element("h3", "", "Counterpoint"), element("p", "answer-paragraph", result.counterpoint));
      body.append(details);
    }
    if (result.reviews?.length) {
      const reviews = disclosure("reviews", "Independent review");
      for (const review of result.reviews) {
        reviews.append(element("h3", "", list([human(review.focus), human(review.verdict)])), element("p", "", review.note));
      }
      side.append(reviews);
    }
    host.append(body, side);
  });
}

function renderPublication(run) {
  const result = !isInvestigation(run) && run.status === "done" && run.result;
  const released = run.editorial?.decision === "release";
  block("publication", [run.id, result, released, run.media], host => {
    host.replaceChildren();
    if (!result) return;
    const actions = element("div", "actions");
    const path = "/runs/" + encodeURIComponent(run.id);
    const kind = result.presentation_format === "scroll-story" ? "scroll story" : "lesson";
    actions.append(link(path + "/episode/", "Open " + (released ? "" : "draft ") + kind + " ↗", "secondary"));
    if (released && run.media?.status === "ready") actions.append(link(path + "/video.mp4", "Watch vertical video ↗", "secondary"));
    host.append(actions);
    if (released && run.media?.detail) host.append(element("p", "meta", run.media.detail));
    if (result.social?.x || result.social?.instagram) {
      const captions = disclosure("captions", released ? "Social captions" : "Draft captions");
      for (const [platform, caption] of [["X", result.social.x], ["Instagram", result.social.instagram]]) {
        const value = resultText(caption);
        if (!value) continue;
        const header = element("div", "section-heading");
        header.append(element("h3", "", platform), copyButton(platform + " caption", value));
        captions.append(header, linkedText(value));
      }
      host.append(captions);
    }
  });
}

function renderEditorial(run) {
  const decision = run.editorial;
  get("editorial-panel").hidden = !decision;
  block("editorial-body", [run.id, decision, snapshot.sources], host => {
    host.replaceChildren();
    if (!decision) return;
    if (decision.reason) host.append(element("p", "", decision.reason));
    if (decision.dispatch_error) host.append(element("p", "warning", decision.dispatch_error));
    if (decision.reviews?.length) {
      const reviews = disclosure("votes", "Reviewer notes");
      for (const review of decision.reviews) {
        reviews.append(element("h3", "", list([human(review.role || "Reviewer"), human(review.vote), review.blocking && "Blocking"])),
          element("p", "", review.reason || "No reason recorded."));
      }
      host.append(reviews);
    }
    if (decision.fragments?.length) {
      const details = disclosure("fragments", "Kept fragments");
      const sources = new Map(snapshot.sources.map(source => [source.id, source]));
      for (const fragment of decision.fragments) {
        details.append(element("h3", "", fragment.headline || "Kept fragment"));
        if (fragment.reason) details.append(element("p", "", fragment.reason));
        for (const id of fragment.source_ids || []) {
          const source = sources.get(id);
          const anchor = source && sourceLink(source.url, source.title || id);
          if (anchor) details.append(anchor);
        }
      }
      host.append(details);
    }
  });
}

function resultText(value) {
  return typeof value === "string" ? value.trim() : value == null ? "" : JSON.stringify(value, null, 2);
}

function copyButton(label, value) {
  const node = element("button", "secondary", "Copy");
  node.type = "button";
  node.dataset.key = "copy-" + label;
  node.setAttribute("aria-label", "Copy " + label);
  node.addEventListener("click", () => copyText(value, node));
  return node;
}

let copyTimeout;
function copyMessage(text) {
  clearTimeout(copyTimeout);
  setText("copy-message", text);
  copyTimeout = setTimeout(() => setText("copy-message", ""), 3200);
}

async function copyText(value, button) {
  if (!value) return;
  try {
    await navigator.clipboard.writeText(value);
    button.textContent = "Copied";
    copyMessage("Copied to clipboard.");
    setTimeout(() => { button.textContent = "Copy"; }, 1400);
  } catch {
    copyMessage("Clipboard unavailable. Select the text to copy it.");
  }
}

function renderTasks(tasks, run) {
  if (!tasks.some(task => task.id === activeTaskId)) {
    activeTaskId = (tasks.find(task => task.status === "running") || tasks.find(task => task.status === "failed") || tasks[0])?.id;
  }
  const selected = tasks.find(task => task.id === activeTaskId);
  const rows = tasks.map(task => [task.id, taskName(task), task.role, task.status, task.wave]);
  setText("task-count", list([run.done + " of " + run.total + " complete", run.failed && run.failed + " failed"]));
  block("task-list", [run.id, rows, activeTaskId], host => {
    host.replaceChildren(...tasks.map(task => {
      const button = element("button");
      button.type = "button";
      button.dataset.key = "task-" + task.id;
      button.setAttribute("aria-pressed", String(task.id === activeTaskId));
      const info = element("span", "", taskName(task));
      info.append(element("span", "meta", task.wave === 2 ? "Delegated follow-up" : human(task.role)));
      const status = element("span", "state", human(task.status));
      status.dataset.state = task.status;
      button.append(info, status);
      button.addEventListener("click", () => inspectTask(task.id));
      return button;
    }));
  });
  const copy = resultText(selected?.result ?? selected?.error);
  get("copy-result").hidden = !copy;
  get("copy-result").onclick = event => copyText(copy, event.currentTarget);
  block("result-body", [selected, run.id], host => {
    host.replaceChildren();
    if (!selected) {
      host.append(element("p", "empty", "Waiting for assignments."));
      return;
    }
    const task = selected;
    host.append(element("h3", "", taskName(task)));
    const model = list([task.model_tier && human(task.model_tier) + " tier", modelLabel(task.model),
      task.model_effort && task.model_effort + " reasoning effort"]);
    if (model) host.append(element("p", "meta", model));
    if (task.model_reason) host.append(element("p", "meta", task.model_reason));
    const timing = list([task.status === "running" && task.lease_until && "Worker lease ends " + when(task.lease_until),
      task.status === "queued" && date(task.available_at) > new Date() && "Available " + when(task.available_at),
      task.attempts && plural(task.attempts, "attempt")]);
    if (timing) host.append(element("p", "meta", timing));
    if (task.parent_id) {
      const parent = tasks.find(other => other.id === task.parent_id);
      host.append(element("p", "meta", "Delegated from " + (parent?.title || task.parent_id) + ". " + (task.why || "")));
      if (parent) {
        const trace = element("button", "link-button", "Inspect original assignment");
        trace.type = "button";
        trace.onclick = () => inspectTask(parent.id);
        host.append(trace);
      }
    }
    if (copy) host.append(linkedText(copy));
    else host.append(element("p", "empty", "No result recorded yet."));
  });
}

function inspectTask(id) {
  activeTaskId = id;
  renderSelected();
  if (matchMedia("(max-width: 740px)").matches) get("result-heading").focus();
}

function renderEvents(run, events) {
  block("event-list", [run.id, run.input_tokens, run.output_tokens, events], host => {
    const rows = element("ol", "events");
    for (const entry of events) {
      const line = element("li");
      line.append(element("time", "meta", when(entry.created_at, clock)), element("span", "", entry.message || entry.type || "Activity recorded"));
      rows.append(line);
    }
    const usage = list([mode(run), run.input_tokens && plural(run.input_tokens, "input token"), run.output_tokens && plural(run.output_tokens, "output token")]);
    host.replaceChildren(element("p", "meta", usage), rows);
    if (!events.length) host.append(element("p", "empty", "No activity recorded for this run."));
  });
}

function renderProgress(run, tasks, events) {
  const running = active(run);
  const live = tasks.filter(task => task.status === "running");
  const latest = events[0];
  const delayed = tasks.find(task => task.status === "queued" && task.error && date(task.available_at) > new Date());
  const status = running && stage(run, tasks);
  block("progress", [run.id, status, run.done, run.total, run.failed, latest, live.map(taskName)], host => {
    host.replaceChildren();
    if (!running) return;
    const heading = element("div", "section-heading");
    heading.append(element("h2", "", status), element("span", "meta", run.done + " of " + run.total + " assignments complete"));
    host.append(heading, progressLine(run));
    if (live.length > 1) {
      const list = element("ul", "working");
      for (const task of live) list.append(element("li", "", taskName(task)));
      host.append(list);
    }
    if (latest) host.append(element("p", "meta", list([when(latest.created_at, clock), latest.message])));
  });
  const failed = tasks.find(task => task.status === "failed");
  const issue = run.error || (running && (delayed?.error || failed?.error)) ||
    (run.status === "failed" && (failed?.error || "The run failed. Check the assignments and activity log."));
  message("run-problem", issue || "");
  get("stop-controls").hidden = !running || !isInvestigation(run);
  const draft = get("steer-body").value;
  get("steer-form").hidden = !running && !draft;
  get("steer").disabled = !online || !running || steering.has(run.id);
  get("stop").disabled = !online;
  if (!running && draft) setText("steer-status", "This run has ended. Your unsent direction is still here to copy.");
  block("directions", [run.id, run.directions], host => {
    host.replaceChildren(...(run.directions || []).map(item => element("p", "meta", "Your direction · " + item.body)));
  });
}

function renderSelected(loading = false) {
  const run = snapshot.runs.find(row => row.id === activeRunId);
  get("run-detail").hidden = !run;
  if (!run) {
    message("run-missing", loading ? "Loading this work…" : "This run is unavailable in this workspace.");
    // A previously visible run may have moved to a private queue. Drop its content.
    for (const id of ["run-meta", "run-state", "run-heading", "run-links", "progress", "run-problem", "directions",
      "answer", "publication", "editorial-body", "task-list", "result-body", "event-list"]) {
      get(id).replaceChildren();
      signatures.delete(id);
    }
    get("copy-result").onclick = null;
    return;
  }
  message("run-missing");
  const tasks = snapshot.tasks.filter(task => task.run_id === run.id);
  const events = snapshot.events.filter(event => event.run_id === run.id);
  setText("run-meta", list([run.persona?.name, isInvestigation(run) ? "Investigation" : "Lesson", mode(run), when(run.created_at)]));
  setText("run-state", outcome(run));
  get("run-state").dataset.state = run.status;
  setText("run-heading", run.topic || title(run));
  get("expand-question").hidden = (run.topic || "").length < 180;
  get("run-heading").classList.toggle("short", !get("expand-question").hidden && get("expand-question").getAttribute("aria-expanded") === "false");
  block("run-links", [run.id, eligible(run), run.editorial_parent, run.editorial?.child_run_id], host => {
    host.replaceChildren();
    if (eligible(run)) {
      if (isInvestigation(run)) {
        host.append(link("/organization/?view=studio&source="+encodeURIComponent(run.id), "Brief Aster →", "aster-link"));
      }
      host.append(outreachLink(run));
    }
    if (run.editorial_parent) host.append(runLink(run.editorial_parent, "View original"));
    if (run.editorial?.child_run_id) host.append(runLink(run.editorial.child_run_id, "View revision →"));
  });
  renderProgress(run, tasks, events);
  renderAnswer(run);
  renderPublication(run);
  renderEditorial(run);
  renderTasks(tasks, run);
  renderEvents(run, events);
}

function render() {
  renderConfig();
  renderSummary();
  renderNetwork(snapshot.operations);
  renderFeed(snapshot.research_feed);
  renderHealth();
  renderGallery();
  renderWork();
  if (activeRunId) renderSelected();
}

function visit(id, { focus = false, question = false, push = true } = {}) {
  if (push) history.pushState(null, "", id ? "/?run=" + encodeURIComponent(id) : "/");
  if (activeRunId !== id) {
    if (activeRunId) drafts.set(activeRunId, get("steer-body").value);
    get("steer-body").value = drafts.get(id) || "";
    setText("steer-status", steering.has(id) ? "Saving…" : "");
    setText("stop-status", "");
    get("stop-confirm").hidden = true;
    get("stop").hidden = false;
    get("confirm-stop").disabled = false;
    for (const section of get("run-detail").querySelectorAll("details[open]")) section.open = false;
    get("expand-question").setAttribute("aria-expanded", "false");
    setText("expand-question", "Show full question");
    activeTaskId = null;
    activeRunId = id;
  }
  get("overview").hidden = Boolean(id);
  get("runs").hidden = !id;
  if (id || !get("run-detail").hidden) renderSelected(true);
  if (focus) {
    window.scrollTo(0, 0);
    if (id) get("run-heading").focus({ preventScroll: true });
    else if (question) get("topic").focus({ preventScroll: true });
  }
  refresh(true);
}

function connection(connected) {
  online = connected;
  const copy = get("copy-sources");
  if (copy) copy.disabled = !connected || copy.hasAttribute("aria-busy");
  get("connection").dataset.state = connected ? "ready" : "offline";
  setText("connection-text", connected ? "Live" : "Offline");
  get("offline").hidden = connected;
  get("connection").title = lastRefresh ? "Last update " + clock.format(lastRefresh) + " · Refresh" : "Refresh studio";
  if (!connected) {
    setText("offline-message", lastRefresh ? "Disconnected. Showing the last update from " + stamp.format(lastRefresh) + ". Retrying…"
      : "The local studio is unavailable. Retrying…");
    get("submit-run").disabled = true;
    get("steer").disabled = true;
    get("stop").disabled = true;
    get("deeper").disabled = true;
    get("signal").classList.remove("busy");
    if (!lastRefresh) {
      setText("now-status", "Activity unavailable");
      setText("mode-hint", "Waiting for the studio to reconnect.");
      setText("run-list", "Recent work is unavailable.");
      setText("network-summary", "Network readings are unavailable.");
      setText("feed-summary", "Project activity is unavailable.");
      if (activeRunId) message("run-missing", "Run details are unavailable while offline.");
    }
  }
}

async function refresh(force = false) {
  clearTimeout(nextUpdate);
  if (pendingRead) {
    if (!force) return;
    pendingRead.abort();
  }
  const controller = new AbortController();
  pendingRead = controller;
  const timeout = setTimeout(() => controller.abort(), 10000);
  try {
    const url = activeRunId ? "/api/state?run=" + encodeURIComponent(activeRunId) : "/api/state";
    const response = await fetch(url, { signal: controller.signal, cache: "no-store", headers: { Accept: "application/json" } });
    if (!response.ok) throw Error("Workspace unavailable.");
    const data = await response.json();
    if (controller !== pendingRead) return;
    if (!Array.isArray(data.runs) || !Array.isArray(data.tasks) || !Array.isArray(data.events)) throw Error("Incomplete state.");
    snapshot = { ...data, sources: data.sources || [], config: data.config || {} };
    lastRefresh = new Date();
    connection(true);
    render();
    return true;
  } catch {
    if (pendingRead === controller) connection(false);
  } finally {
    clearTimeout(timeout);
    if (pendingRead === controller) {
      pendingRead = null;
      nextUpdate = setTimeout(refresh, document.hidden ? 12000 : 1300);
    }
  }
}

async function post(url, body) {
  const response = await fetch(url, {
    method: "POST",
    signal: AbortSignal.timeout(30000),
    headers: { "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify(body),
  });
  const data = await response.json();
  if (!response.ok) throw Error(data.error || "The studio could not complete the request.");
  return data;
}

function showInstant(topic, answer, source) {
  instantQuestion = topic;
  get("instant").hidden = false;
  setText("instant-question", topic);
  const research = source === "research";
  const label = research ? "Project update" : "Network update";
  setText("instant-when", source ? label + " · Answered " + clock.format(new Date()) : "No research started");
  const host = get("instant-answer");
  const observation = source === "operations" && /^(.+)\n\nLast check at ([^\n]+)\.\n([\s\S]+)$/.exec(answer);
  if (observation) {
    const [, brief, stamp, readings] = observation;
    const fold = disclosure("instant-readings", "Readings · " + stamp);
    fold.append(element("p", "quick-copy", readings));
    host.replaceChildren(element("p", "quick-copy", brief), fold);
  } else {
    host.replaceChildren(linkedText(answer, "quick-copy"));
  }
  get("instant-answer").classList.toggle("warning", !source);
  get("instant-source").dataset.monitor = source ? (research ? "development" : "network") : "";
  setText("instant-source", source ? (research ? "View project updates →" : "View network checks →") : "View monitoring →");
  setText("deeper", source ? "Investigate further" : "Start live investigation");
}

function dismissInstant() {
  instantQuestion = null;
  get("instant").hidden = true;
  get("instant-answer").replaceChildren();
  setText("instant-question", "");
}

// Only a digest and the retry id survive a reload in this tab. Never store question text.
async function startRun(payload) {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(JSON.stringify(payload)));
  const key = "studio.pending." + Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, "0")).join("");
  let request = pendingRequests.get(key);
  try { request ||= sessionStorage.getItem(key); } catch { /* Storage may be disabled. */ }
  if (!/^[0-9a-f]{32}$/.test(request)) request = crypto.randomUUID().replaceAll("-", "");
  pendingRequests.set(key, request);
  try { sessionStorage.setItem(key, request); } catch { /* Retain the in-memory id. */ }
  const { id } = await post("/api/runs", { ...payload, request_id: request });
  if (!/^[0-9a-f]{32}$/.test(id)) throw Error("Couldn’t confirm the run. Retry to check the same request.");
  pendingRequests.delete(key);
  try { sessionStorage.removeItem(key); } catch { /* No persistent storage. */ }
  return id;
}

async function submitRun(event, deeper = null) {
  event.preventDefault();
  if (submitting || !online || (deeper ? get("deeper").disabled : get("submit-run").disabled)) return;
  message("form-error");
  get("sent").replaceChildren();
  const text = get("topic").value;
  const topic = deeper || text.trim();
  const { openai_available: configured, model_provider: provider } = snapshot.config;
  const format = get("format").value;
  if (deeper && format !== "investigation") return;
  const count = get("count").valueAsNumber;
  if (deeper && (!Number.isInteger(count) || count < 2 || count > 12)) {
    get("options").hidden = false;
    get("settings").setAttribute("aria-expanded", "true");
    message("form-error", "Choose 2 to 12 assignments for a live investigation.");
    get("count").focus();
    return;
  }
  const limit = format === "investigation" ? 2000 : 240;
  if (!topic || topic.length > limit) {
    message("form-error", "Enter a question up to " + number.format(limit) + " characters.");
    get("topic").focus();
    return;
  }
  const payload = { topic, count, mode: format === "demo" ? "demo" : "openai" };
  const unchanged = () => !activeRunId && get("topic").value === text &&
    (deeper || (get("format").value === format && Number(get("count").value) === count));
  submitting = true;
  renderConfig();
  try {
    if (format === "investigation") {
      payload.presentation_format = "investigation";
      if (!deeper) {
        // Only an explicit miss may fall through to a paid investigation.
        try {
          const reply = await post("/api/ask", { topic });
          if (typeof reply.answer === "string" && reply.answer.trim() && ["operations", "research"].includes(reply.source)) {
            showInstant(topic, reply.answer, reply.source);
            if (unchanged()) get("topic").value = "";
            return;
          }
          if (reply.answer !== null || reply.source !== null) throw Error("Unexpected update.");
        } catch {
          showInstant(topic, "Couldn’t check the local updates. Try asking again.", null);
          return;
        }
        if (!unchanged()) {
          message("form-error", "Your question or settings changed. Ask again when ready.");
          return;
        }
      }
      if (!snapshot.config.openai_available || !configured) {
        message("form-error", snapshot.config.provider_status?.auth === "checking" || snapshot.config.openai_available
          ? "No research started. Ask again when the provider is ready." : "This question needs a live investigation. Set up live research first.");
        return;
      }
      if (provider !== snapshot.config.model_provider) {
        message("form-error", "The live provider changed. Check the new settings and ask again.");
        return;
      }
    }
    const id = await startRun(payload);
    dismissInstant();
    if (unchanged()) {
      if (!deeper) get("topic").value = "";
      visit(id, { focus: true });
    } else {
      get("sent").replaceChildren(runLink(id, "Work started. View progress →"));
      refresh(true);
    }
  } catch (error) {
    message("form-error", error.name === "Error" ? error.message : "No confirmation received. Retry to check the same request.");
  } finally {
    submitting = false;
    renderConfig();
  }
}

form.addEventListener("submit", submitRun);
get("deeper").onclick = event => { if (instantQuestion) submitRun(event, instantQuestion); };
get("dismiss").onclick = () => { dismissInstant(); get("topic").focus(); };
get("topic").addEventListener("keydown", event => {
  if (event.key === "Enter" && (event.metaKey || event.ctrlKey) && !event.isComposing) {
    event.preventDefault();
    form.requestSubmit();
  }
});
get("settings").addEventListener("click", () => {
  get("options").hidden = !get("options").hidden;
  get("settings").setAttribute("aria-expanded", String(!get("options").hidden));
});
get("count").addEventListener("invalid", () => {
  get("options").hidden = false;
  get("settings").setAttribute("aria-expanded", "true");
});
get("format").addEventListener("change", () => {
  message("form-error");
  renderConfig();
  const count = get("count");
  if (Number(count.value) < Number(count.min) || Number(count.value) > Number(count.max)) count.value = 6;
});
get("filters").addEventListener("click", event => {
  const target = event.target.closest("button[data-filter]");
  if (!target) return;
  filter = target.dataset.filter;
  showAll = false;
  for (const button of get("filters").querySelectorAll("button")) button.setAttribute("aria-pressed", String(button === target));
  renderWork();
});
get("show-all").onclick = () => { showAll = !showAll; renderWork(); };
get("expand-question").onclick = event => {
  const expanded = event.target.getAttribute("aria-expanded") === "true";
  event.target.setAttribute("aria-expanded", String(!expanded));
  event.target.textContent = expanded ? "Show full question" : "Show less";
  get("run-heading").classList.toggle("short", expanded);
};
get("steer-form").addEventListener("submit", async event => {
  event.preventDefault();
  if (get("steer").disabled) return;
  const id = activeRunId;
  const body = get("steer-body").value;
  steering.add(id);
  get("steer").disabled = true;
  setText("steer-status", "Saving…");
  try {
    await post("/api/runs/steer", { id, body });
    if (activeRunId === id) {
      if (get("steer-body").value === body) get("steer-body").value = "";
      setText("steer-status", "Saved for the next step.");
    } else if (drafts.get(id) === body) drafts.delete(id);
    refresh(true);
  } catch (error) {
    if (activeRunId === id) setText("steer-status", error.message);
  } finally {
    steering.delete(id);
    if (activeRunId === id) renderSelected();
  }
});
function confirmStop(confirming) {
  get("stop-confirm").hidden = !confirming;
  get("stop").hidden = confirming;
  get(confirming ? "cancel-stop" : "stop").focus();
}
get("stop").onclick = () => confirmStop(true);
get("cancel-stop").onclick = () => confirmStop(false);
get("confirm-stop").onclick = async () => {
  const id = activeRunId;
  get("confirm-stop").disabled = true;
  setText("stop-status", "Stopping…");
  try {
    const result = await post("/api/runs/stop", { id });
    if (!result.stopped) throw Error("The investigation could not be stopped.");
    if (activeRunId === id) setText("stop-status", "Stopped.");
    refresh(true);
  } catch (error) {
    if (activeRunId === id) {
      setText("stop-status", error.message);
      get("confirm-stop").disabled = false;
    }
  }
};

const more = document.querySelector(".more");
document.addEventListener("click", event => {
  const anchor = event.target.closest("a");
  if (!more.contains(event.target) || anchor) more.open = false;
  if (!anchor || event.defaultPrevented || event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  if (anchor.dataset.run || anchor.hasAttribute("data-home")) {
    event.preventDefault();
    visit(anchor.dataset.run || null, { focus: true, question: anchor.dataset.home === "ask" });
  } else if (anchor.origin === location.origin && anchor.pathname === "/" && anchor.hash) {
    event.preventDefault();
    history.pushState(null, "", anchor.getAttribute("href"));
    if (anchor.hash !== "#main" && activeRunId) visit(null, { push: false });
    if (anchor.dataset.monitor) {
      const monitor = get(anchor.dataset.monitor);
      monitor.open = true;
      monitor.scrollIntoView({ block: "start" });
    } else showAnchor();
  }
});
document.addEventListener("keydown", event => {
  if (event.key === "Escape" && more.open) {
    more.open = false;
    more.querySelector("summary").focus();
  }
});
function showAnchor() {
  const target = get(location.hash.slice(1));
  if (!target || target.hidden) return;
  if (target.tagName === "DETAILS") target.open = true;
  target.scrollIntoView();
}
window.addEventListener("popstate", () => {
  visit(requestedRun(), { push: false });
  showAnchor();
});
document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(true); });
get("connection").onclick = get("retry").onclick = () => refresh(true);
visit(activeRunId, { push: false });
showAnchor();
