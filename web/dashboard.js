"use strict";
const get = (id) => document.getElementById(id);
const number = new Intl.NumberFormat("en-US");
const time = new Intl.DateTimeFormat("en-US", {
  hour: "2-digit", minute: "2-digit", second: "2-digit",
});
const runDate = new Intl.DateTimeFormat("en-US", {
  month: "short", day: "numeric", hour: "2-digit", minute: "2-digit",
});
const complete = new Set(["done", "complete", "completed", "success", "succeeded"]);
const failed = new Set(["failed", "error"]);
const modelTiers = { worker: "Worker", analyst: "Analyst", lead: "Lead" };
const signatures = new Map();
const form = get("run-form");
const openAiInput = get("openai-mode");
let snapshot = { runs: [], tasks: [], events: [], sources: [], config: {} };
let activeRunId = new URLSearchParams(window.location.search).get("run");
let activeTaskId = null;
let hasConnected = false;
let nextUpdate = null;
let inFlight = null;
let submitting = false;
let copiedResult = "";

function element(tag, className, content) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (content !== undefined) node.textContent = content;
  return node;
}

function setText(id, content) {
  const node = get(id);
  if (node.textContent !== String(content)) node.textContent = content;
}

function block(name, values, render) {
  const key = JSON.stringify(values);
  if (signatures.get(name) === key) return;
  signatures.set(name, key);
  const host = get(name);
  const focusKey = host.contains(document.activeElement) ? document.activeElement.dataset.focusKey : null;
  const offset = host.scrollTop;
  render(host);
  host.scrollTop = offset;
  if (focusKey) {
    const replacement = Array.from(host.querySelectorAll("[data-focus-key]"))
      .find((node) => node.dataset.focusKey === focusKey);
    replacement?.focus({ preventScroll: true });
  }
}

function empty(host, text) {
  host.replaceChildren(element("p", "empty", text));
}

function statusValue(value) {
  return String(value ?? "queued").toLowerCase();
}

function statusLabel(value) {
  const status = statusValue(value);
  if (complete.has(status)) return "Complete";
  return status.replace(/[_-]/g, " ");
}

function statusTag(value) {
  const badge = element("span", "state-tag", statusLabel(value));
  badge.dataset.state = statusValue(value);
  return badge;
}

function asCount(value) {
  const numeric = Number(value);
  return Number.isInteger(numeric) && numeric >= 0 ? numeric : 0;
}

function normalizeTime(raw) {
  if (!raw) return null;
  const value = typeof raw === "number" && raw < 1e11 ? raw * 1000 : raw;
  const parsed = new Date(value);
  return Number.isFinite(parsed.getTime()) ? parsed : null;
}

function eventDate(value) {
  return normalizeTime(value.created_at ?? value.createdAt ?? value.timestamp ?? value.ts ?? value.at ?? value.time);
}

function runMode(value, provider) {
  if (value !== "openai") return "Local demo";
  return provider === "codex" ? "Codex plan" : "OpenAI API";
}

function ownerName(run) {
  return typeof run?.persona?.name === "string" ? run.persona.name : "";
}

function safeLink(href) {
  try {
    const url = new URL(href);
    return url.protocol === "https:" || url.protocol === "http:" ? url.href : null;
  } catch {
    return null;
  }
}

function textLink(href, label) {
  const link = element("a", null, label);
  link.href = href;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  return link;
}

function appendLinkedText(node, content) {
  const pattern = /https?:\/\/[^\s<>"')\]}]+/g;
  let offset = 0;
  for (const match of content.matchAll(pattern)) {
    const token = match[0].replace(/[.,;:]+$/, "");
    const url = safeLink(token);
    if (!url) continue;
    node.append(document.createTextNode(content.slice(offset, match.index)));
    node.append(textLink(url, token));
    offset = match.index + token.length;
  }
  node.append(document.createTextNode(content.slice(offset)));
}

function resultValue(value) {
  if (typeof value === "string") return value.trim();
  if (value !== null && value !== undefined) return JSON.stringify(value, null, 2);
  return "";
}

function modelLabel(model) {
  if (typeof model !== "string") return "";
  if (model === "codex-default") return "Codex CLI default";
  if (model === "local") return "Local step";
  return model;
}

function taskModel(task) {
  const tier = Object.hasOwn(modelTiers, task.model_tier) ? modelTiers[task.model_tier] + " tier" : "";
  return [tier, modelLabel(task.model)].filter(Boolean).join(" · ");
}

function renderConfig() {
  const cfg = snapshot.config;
  const available = cfg.openai_available === true;
  const codex = cfg.model_provider === "codex";
  const provider = cfg.provider_status || {};
  const liveLabel = codex ? "Codex plan" : "OpenAI API";
  get("openai-label").querySelector("span").textContent = liveLabel;
  openAiInput.disabled = !available;
  if (!available && openAiInput.checked) form.querySelector('[value="demo"]').checked = true;
  const useOpenAi = openAiInput.checked;
  const tiers = Object.entries(modelTiers)
    .map(([key, label]) => [label, modelLabel(cfg.models?.[key])])
    .filter(([, model]) => model);
  if (useOpenAi) {
    const modelHint = tiers.length === 3 && tiers.every(([, model]) => model === tiers[0][1])
      ? " All tiers use " + tiers[0][1] + "."
      : tiers.length ? " " + tiers.map(([label, model]) => label + " uses " + model).join(" · ") + "." : "";
    setText("mode-hint", (codex ? "Uses the Codex allowance shared with your ChatGPT account." : "Calls the OpenAI API and uses token credits.") + modelHint);
  } else if (available) {
    setText("mode-hint", "Runs with local fixtures and makes zero model calls.");
  } else {
    setText("mode-hint", codex ? "Live work needs a ChatGPT sign-in in the local Codex CLI." : "Live work needs an OpenAI API key.");
  }
  const cap = asCount(cfg.workers);
  get("worker-cap").hidden = cap < 1;
  if (cap > 0) {
    const general = cfg.pool?.roles?.general;
    const capacity = codex ? " · Codex plan"
      : general?.profiles ? " · " + general.available + " API slots available" + (general.cooling_groups ? " · provider cooldown active" : "") : "";
    setText("worker-cap", number.format(cap) + (cap === 1 ? " worker slot" : " worker slots") + capacity);
  }
  const windows = (provider.windows || []).map(w => {
    const label = w.minutes === 10080 ? "Weekly" : w.minutes === 300 ? "5-hour" : w.minutes + "-minute";
    const reset = normalizeTime(w.resets_at);
    return label + " allowance · " + (100 - w.used_percent) + "% remaining" + (reset ? " · Resets " + runDate.format(reset) : "");
  });
  const allowance = codex ? [...windows, provider.reason].filter(Boolean).join("\n") : "";
  setText("codex-allowance", allowance);
  get("codex-allowance").hidden = !allowance;
  const count = get("count");
  const max = asCount(cfg.max_assignments);
  if (max > 0) {
    const changed = count.max !== String(max);
    count.max = max;
    if (changed && Number(count.value) > max) count.value = max;
  } else {
    count.removeAttribute("max");
  }
}

function renderMetrics() {
  const tasks = snapshot.tasks.filter((task) => !["lead", "analyst", "synthesist"].includes(task.role));
  const useTasks = tasks.length && !snapshot.runs.some((run) => typeof run.total === "number");
  const sum = (field) => snapshot.runs.reduce((total, run) => total + asCount(run[field]), 0);
  setText("metric-runs", number.format(snapshot.runs.length));
  setText("metric-tasks", number.format(useTasks ? tasks.length : sum("total")));
  setText("metric-done", number.format(useTasks ? tasks.filter((task) => complete.has(statusValue(task.status))).length : sum("done")));
  setText("metric-failed", number.format(useTasks ? tasks.filter((task) => failed.has(statusValue(task.status))).length : sum("failed")));
}

function chooseRun(id) {
  if (activeRunId === id) return;
  activeRunId = id;
  activeTaskId = null;
  render();
}

function renderRuns(runs) {
  get("run-count").hidden = false;
  setText("run-count", number.format(runs.length));
  block("run-list", [runs.map(({ id, topic, status, mode, model_provider, created_at, createdAt, persona }) =>
    ({ id, topic, status, mode, model_provider, created_at, createdAt, persona })), activeRunId], (host) => {
    if (!runs.length) {
      empty(host, "No runs yet. Enter a research question above.");
      return;
    }
    host.replaceChildren(...runs.map((run) => {
      const button = element("button");
      button.type = "button";
      button.setAttribute("aria-pressed", String(run.id === activeRunId));
      button.dataset.focusKey = "run-" + run.id;
      const text = element("span");
      text.append(element("span", "row-title", run.topic || "Untitled run"));
      const created = eventDate(run);
      text.append(element("span", "row-meta", [ownerName(run), runMode(run.mode, run.model_provider), created ? runDate.format(created) : ""].filter(Boolean).join(" · ")));
      button.append(text, statusTag(run.status));
      button.addEventListener("click", () => chooseRun(run.id));
      return button;
    }));
  });
}

function renderRunMeta(run) {
  const badge = get("run-state");
  const host = get("run-meta");
  badge.hidden = !run;
  host.hidden = !run;
  if (!run) return;
  badge.dataset.state = statusValue(run.status);
  badge.textContent = run.status === "done" ? "Assignments complete" : statusLabel(run.status);
  block("run-meta", [run.id, run.done, run.failed, run.total, run.mode, run.model_provider, run.paused_for_provider, run.status, run.result, run.persona, run.input_tokens, run.output_tokens, run.media, run.editorial], (section) => {
    const total = asCount(run.total);
    const done = asCount(run.done);
    const failures = asCount(run.failed);
    const ownerAndMode = [ownerName(run), runMode(run.mode, run.model_provider)].filter(Boolean).join(" · ");
    const line = element("span", null, ownerAndMode + " · " + number.format(done) + " of " + number.format(total) + " assignments complete" + (failures ? " · " + number.format(failures) + " failed" : ""));
    const progress = element("progress", "progress-line");
    progress.max = Math.max(1, total);
    progress.value = Math.min(Math.max(1, total), done + failures);
    progress.setAttribute("aria-label", "Assignments settled");
    section.replaceChildren(line, progress);
    if (run.paused_for_provider) {
      section.append(element("span", null, "Waiting for its original provider, " + runMode(run.mode, run.model_provider) + "."));
    }
    const inputTokens = asCount(run.input_tokens);
    const outputTokens = asCount(run.output_tokens);
    if (inputTokens + outputTokens > 0) {
      section.append(element("span", null, number.format(inputTokens) + " input tokens · " + number.format(outputTokens) + " output tokens"));
    }
    if (run.status === "done" && run.result && typeof run.result === "object") {
      const publication = element("div", "publication");
      const headline = element("h3", null, run.result.title || "Generated episode");
      const decision = run.editorial?.decision;
      const released = decision === "release";
      const story = run.result.presentation_format === "scroll-story";
      const actions = element("div", "episode-actions");
      const linkLabel = story && released ? "Open scroll story ↗" : released ? "Open reviewed presentation ↗" : "Open draft presentation ↗";
      const link = element("a", "quiet-button episode-link", linkLabel);
      link.href = "/runs/" + encodeURIComponent(run.id) + "/episode/";
      actions.append(link);
      if (released && run.media?.status === "ready") {
        const video = element("a", "quiet-button episode-link", "Watch vertical video");
        video.href = "/runs/" + encodeURIComponent(run.id) + "/video.mp4";
        actions.append(video);
      }
      if (decision) {
        const editorial = element("a", "quiet-button episode-link", "Read editorial decision");
        editorial.href = "#editorial-panel";
        actions.append(editorial);
      }
      publication.append(headline, actions);
      const outcome = new Map([
        ["discard", "Editorial declined this draft before rendering."],
        ["salvage", "Editorial kept parts of this draft and closed the run."],
        ["revise", "Editorial requested changes to this draft."],
        ["withheld", "Release awaits owner review."]
      ]).get(decision);
      if (outcome) publication.append(element("p", "publication-status", outcome));
      if (released && run.media?.detail) publication.append(element("p", "publication-status", run.media.detail));
      section.append(publication);
      const captions = run.result.social;
      if (captions && typeof captions === "object" && (captions.x || captions.instagram)) {
        const details = element("details", "caption-details");
        details.append(element("summary", null, released ? "Show social captions" : "Preview caption drafts"));
        for (const [platform, caption] of [["X", captions.x], ["Instagram", captions.instagram]]) {
          const value = resultValue(caption);
          if (!value) continue;
          const preview = element("pre", "result-copy");
          appendLinkedText(preview, value);
          const captionHeading = element("div", "caption-heading");
          captionHeading.append(element("h3", null, platform));
          const button = element("button", "quiet-button", "Copy");
          button.type = "button";
          button.setAttribute("aria-label", "Copy " + platform + " caption");
          button.addEventListener("click", () => copyText(value, button));
          captionHeading.append(button);
          details.append(captionHeading, preview);
        }
        section.append(details);
      }
    }
  });
}

function renderEditorial(run) {
  const decision = run?.editorial;
  const panel = get("editorial-panel");
  panel.hidden = !decision || typeof decision !== "object";
  if (panel.hidden) return;
  const badge = get("editorial-state");
  badge.dataset.state = statusValue(decision.decision);
  badge.textContent = decision.decision ? statusLabel(decision.decision) : statusLabel(decision.status);
  block("editorial-body", [run.id, decision, snapshot.sources], (host) => {
    host.replaceChildren();
    if (decision.reason) host.append(element("p", "editorial-reason", decision.reason));
    const reviews = Array.isArray(decision.reviews) ? decision.reviews : [];
    if (reviews.length) {
      const list = element("ul", "editorial-reviews");
      for (const review of reviews) {
        if (!review || typeof review !== "object") continue;
        const item = element("li");
        const heading = element("div", "review-heading");
        heading.append(element("h3", null, statusLabel(review.role || "Reviewer")), statusTag(review.vote));
        if (review.blocking === true) heading.append(statusTag("block"));
        item.append(heading, element("p", null, review.reason || "No reason recorded."));
        list.append(item);
      }
      host.append(list);
    }

    const fragments = Array.isArray(decision.fragments) ? decision.fragments : [];
    if (fragments.length) {
      const section = element("section", "editorial-section");
      section.append(element("h3", null, "Kept fragments"));
      const byId = new Map(snapshot.sources.map((source) => [source.id, source]));
      const list = element("ul", "editorial-fragments");
      for (const fragment of fragments) {
        if (!fragment || typeof fragment !== "object") continue;
        const item = element("li");
        item.append(element("h3", null, fragment.headline || "Kept fragment"));
        if (fragment.reason) item.append(element("p", null, fragment.reason));
        const sourceIds = Array.isArray(fragment.source_ids) ? fragment.source_ids : [];
        for (const sourceId of sourceIds) {
          const source = byId.get(sourceId);
          const href = source && safeLink(source.url);
          if (href) item.append(textLink(href, source.title || sourceId));
        }
        list.append(item);
      }
      section.append(list);
      host.append(section);
    }
    if (decision.child_run_id) {
      const link = element("a", "quiet-button editorial-child", "Open follow-up campaign ↗");
      link.href = "/?run=" + encodeURIComponent(decision.child_run_id) + "#runs";
      host.append(link);
    }
  });
}

function taskName(task) {
  return task.title || task.role || "Untitled assignment";
}

function renderTasks(tasks, run) {
  if (!tasks.some((task) => task.id === activeTaskId)) {
    activeTaskId = tasks.find((task) => task.role === "lead")?.id ?? tasks[0]?.id ?? null;
  }
  const rows = tasks.map(task => [task.id, taskName(task), task.status, task.wave, task.role, taskModel(task)]);
  block("task-list", [run?.id, rows, activeTaskId], (host) => {
    if (!tasks.length) {
      empty(host, run ? "Waiting for assignments in this run." : "Start a run to see its assignments.");
      return;
    }
    host.replaceChildren(...tasks.map((task) => {
      const button = element("button");
      button.type = "button";
      button.setAttribute("aria-pressed", String(task.id === activeTaskId));
      button.dataset.focusKey = "task-" + task.id;
      const text = element("span");
      text.append(element("span", "row-title", taskName(task)));
      text.append(element("span", "row-meta", [task.wave === 2 ? "Delegated follow-up" : task.role, taskModel(task)].filter(Boolean).join(" · ")));
      button.append(text, statusTag(task.status));
      button.addEventListener("click", () => {
        activeTaskId = task.id;
        render();
      });
      return button;
    }));
  });
}

function renderResult(task) {
  const source = task && (task.result ?? task.error);
  copiedResult = resultValue(source);
  get("copy-result").hidden = !copiedResult;
  const effort = ["low", "medium", "high"].includes(task?.model_effort) ? task.model_effort + " reasoning effort" : "";
  const model = [task ? taskModel(task) : "", effort].filter(Boolean).join(" · ");
  const reason = typeof task?.model_reason === "string" ? task.model_reason : "";
  block("result-body", [task?.id, task?.title, task?.status, task?.parent_id, task?.why, model, reason, copiedResult], (host) => {
    if (!task) {
      empty(host, "Select an assignment to inspect its result.");
      return;
    }
    const title = element("h3", "result-title", taskName(task));
    const details = [];
    if (model) details.push(element("p", "row-meta", model));
    if (reason) details.push(element("p", "row-meta", reason));
    if (task.parent_id) {
      const parent = snapshot.tasks.find(item => item.id === task.parent_id);
      details.push(element("p","row-meta","Delegated from " + (parent?.title || task.parent_id) + ". " + (task.why || "")));
      if (parent) {
        const trace=element("button","quiet-button","Inspect originating assignment");
        trace.onclick=()=>{activeTaskId=parent.id;render();};
        details.push(trace);
      }
    }
    if (!copiedResult) {
      host.replaceChildren(title, ...details, element("p", "empty", "This assignment has no result yet."));
      return;
    }
    const preview = element("pre", "result-copy");
    appendLinkedText(preview, copiedResult);
    host.replaceChildren(title, ...details, preview);
  });
}

function renderEvents(events, run) {
  block("event-list", [run?.id, events], (host) => {
    if (!events.length) {
      empty(host, run ? "No activity has been recorded for this run." : "Activity appears when a run starts.");
      return;
    }
    const list = element("ol", "event-items");
    [...events].sort((left, right) => (eventDate(right)?.getTime() ?? 0) - (eventDate(left)?.getTime() ?? 0))
      .forEach((event) => {
        const line = element("li");
        const when = eventDate(event);
        if (when) {
          const tag = element("time", null, time.format(when));
          tag.dateTime = when.toISOString();
          line.append(tag);
        }
        line.append(element("span", null, event.message || event.type || "Activity recorded"));
        list.append(line);
      });
    host.replaceChildren(list);
  });
}

function renderSources(sources) {
  block("source-list", sources, (host) => {
    const entries = sources.flatMap((source) => {
      const href = safeLink(source.url);
      if (!href) return [];
      const item = textLink(href, "");
      item.append(element("span", null, source.title || new URL(href).hostname));
      const arrow = element("span", null, "↗");
      arrow.setAttribute("aria-hidden", "true");
      item.append(arrow);
      return [item];
    });
    if (entries.length) host.replaceChildren(...entries);
    else empty(host, "The service supplied no research sources.");
  });
}

function render() {
  const runs = snapshot.runs;
  if (!runs.some((run) => run.id === activeRunId)) {
    activeRunId = runs[0]?.id ?? null;
    activeTaskId = null;
  }
  const run = runs.find((candidate) => candidate.id === activeRunId);
  const tasks = snapshot.tasks.filter((task) => run && task.run_id === run.id);
  const events = snapshot.events.filter((event) => run && event.run_id === run.id);
  renderConfig();
  const unread=snapshot.attention?.unread||0;
  setText("owner-inbox",unread ? "Owner inbox · "+unread+" new" : "Owner inbox");
  get("owner-inbox").classList.toggle("needs-attention",unread>0);
  renderMetrics();
  renderRuns(runs);
  renderRunMeta(run);
  get("steer-form").hidden = !run || !["queued","running"].includes(run.status);
  if (get("steer-form").dataset.run !== String(run?.id)) {
    get("steer-body").value = ""; setText("steer-status","");
    get("steer-form").dataset.run = String(run?.id);
  }
  block("directions", [run?.id,run?.directions], (host) => {
    host.replaceChildren(...(run?.directions || []).map(d => element("p","quiet", "Your direction · "+d.body)));
  });
  renderEditorial(run);
  renderTasks(tasks, run);
  renderResult(tasks.find((task) => task.id === activeTaskId));
  renderEvents(events, run);
  renderSources(snapshot.sources);
}

function setConnection(state, label) {
  get("connection").dataset.state = state;
  setText("connection-text", label);
}

function refresh() {
  if (inFlight) return inFlight;
  inFlight = (async () => {
    try {
      const url = activeRunId ? "/api/state?run=" + encodeURIComponent(activeRunId) : "/api/state";
      const response = await fetch(url, { headers: { Accept: "application/json" }, cache: "no-store" });
      if (!response.ok) throw new Error("Could not get workspace state.");
      const data = await response.json();
      if (!Array.isArray(data.runs) || !Array.isArray(data.tasks) || !Array.isArray(data.events)) {
        throw new Error("The service returned an unexpected state.");
      }
      snapshot = { ...data, sources: Array.isArray(data.sources) ? data.sources : [], config: data.config || {} };
      hasConnected = true;
      setConnection("ready", "Local service ready");
      render();
    } catch {
      setConnection("offline", hasConnected ? "Connection lost" : "Service unavailable");
      if (!hasConnected) empty(get("run-list"), "The local service is unavailable. Retrying automatically.");
    } finally {
      inFlight = null;
      clearTimeout(nextUpdate);
      nextUpdate = setTimeout(refresh, document.hidden ? 10000 : 1500);
    }
  })();
  return inFlight;
}

function formError(message = "") {
  const messageNode = get("form-error");
  messageNode.textContent = message;
  messageNode.hidden = !message;
}

async function submitRun(event) {
  event.preventDefault();
  if (submitting) return;
  formError();
  const values = new FormData(form);
  const topic = String(values.get("topic") || "").trim();
  const count = Number(values.get("count"));
  const mode = values.get("mode") === "openai" ? "openai" : "demo";
  if (!topic) {
    formError("Enter a research question.");
    get("topic").focus();
    return;
  }
  if (!Number.isInteger(count) || count < 1) {
    formError("Enter a whole number of assignments.");
    get("count").focus();
    return;
  }
  const submit = get("submit-run");
  submitting = true;
  submit.disabled = true;
  const originalLabel = submit.firstChild.textContent;
  submit.firstChild.textContent = "Starting… ";
  try {
    const response = await fetch("/api/runs", {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({ topic, count, mode }),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof data.error === "string" && data.error ? data.error : "The run could not start.");
    const id = data.id ?? data.run_id ?? data.run?.id;
    if (inFlight) await inFlight;
    activeRunId = id ?? null;
    activeTaskId = null;
    await refresh();
  } catch (error) {
    formError(error.message || "The run could not start.");
  } finally {
    submit.disabled = false;
    submit.firstChild.textContent = originalLabel;
    submitting = false;
  }
}

async function copyText(value, button) {
  if (!value) return;
  try {
    await navigator.clipboard.writeText(value);
    button.textContent = "Copied";
    setText("copy-message", "Copied to clipboard.");
    setTimeout(() => { button.textContent = "Copy"; }, 1300);
  } catch {
    setText("copy-message", "Clipboard unavailable. Select the text to copy it.");
  }
}

form.addEventListener("submit", submitRun);
form.querySelectorAll('[name="mode"]').forEach((input) => input.addEventListener("change", renderConfig));
get("copy-result").addEventListener("click", (event) => copyText(copiedResult, event.currentTarget));
document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
refresh();

get("steer-form").addEventListener("submit", async event => {
  event.preventDefault();
  const button = event.submitter;
  button.disabled = true;
  try {
    const result = await fetch("/api/runs/steer",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({id:activeRunId,body:get("steer-body").value})});
    const data = await result.json();
    if (!result.ok) throw Error(data.error || "Interjection did not reach the run.");
    get("steer-body").value = "";setText("steer-status","Saved for the next stage.");await refresh();
  } catch(error) {setText("steer-status",error.message);} finally {button.disabled=false;}
});
