// node --test tests/test_dashboard_ui.cjs with playwright-core on NODE_PATH.
// Everything is served by the fixture. No server, account or model calls.
const { test, before, after } = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const { chromium } = require("playwright-core");
const base = "http://localhost:39808";
const id = "a".repeat(32), other = "b".repeat(32), lesson = "c".repeat(32);
const now = Math.floor(Date.now() / 1000);
let browser;
before(async () => { browser = await chromium.launch({ headless: true, executablePath: process.env.CHROME_PATH }); });
after(async () => browser?.close());

function state() {
  const result = {
    reviewed: true, answer: "A digest lets you check a copy of the data. You still need a source for the bytes.",
    limit: "A matching hash alone says nothing about how long the data will remain available.",
    counterpoint: "Some archival services retain extra copies.", next_check: "Check the retention policy for the target network.",
    steps: [{ kind: "fact", text: "Compare the hash to the recorded commitment.", evidence_ids: ["E1"] }],
    evidence: [{ id: "E1", source_id: "da", finding: "The commitment can be compared.", quote: "The verifier recomputes the hash.",
      passage: "A copy is required. The verifier recomputes the hash.", caveat: "This assumes a copy is available." }],
    sources: [{ id: "da", title: "Data availability", status: "Documented", url: "https://example.org/da", source_pin: "https://example.org/pin" }],
    reviews: [{ focus: "Evidence", verdict: "approve", note: "Matches the source." }],
  };
  const run = { id, topic: "Can you recover a file from its hash?", status: "answered", total: 6, done: 6,
    presentation_format: "investigation", outreach_eligible: true, mode: "openai", model_provider: "codex", created_at: now, updated_at: now, result };
  return {
    config: { openai_available: true, model_provider: "codex", workers: 4, models: { lead: "codex-default" } },
    attention: { open: 157, unread: 155 }, health: { ready: true, active_runs: 0, workers: 4, desks: 8, next_check: now + 600,
      docs: { checked: now, revision: "1".repeat(40) }, outreach: { active: 0, review: 2 } },
    operations: { enabled: true, checked_at: now, summary: "3 of 3 RPCs responding · zkSYS head advancing · 4 operator signals missing",
      checks: [{ id: "zksys_head", label: "zkSYS Genesis testnet head", status: "healthy", head: 202541, delta: 4,
        detail: "Advancing.", source: "sample.example", observed_at: now, history: [202532, 202533, 202533, 202535, 202537, 202541].map(head => ({ head })) }] },
    research_feed: { status: "partial", checked: 6, total: 12, last_checked: now, docs_checked: now, docs_stale: true,
      items: [{ project: "Syscoin Core", repo: "syscoin/syscoin", kind: "merged", title: "Update the documentation for data availability and network support",
        at: now, url: "https://example.org/changes" }], roadmap: [{ title: "Protocol roadmap", status: "Planned", url: "https://example.org/roadmap" }] },
    runs: [run, { ...run, id: other, status: "failed", updated_at: now - 3600, error: "Review could not finish.", result: null,
      topic: "How much data does the rollup post?" },
      { ...run, id: lesson, status: "done", presentation_format: null, updated_at: now - 7200, persona: { name: "Core Watch" },
        topic: "Explain merged mining", result: { title: "One hash, two networks", social: { x: "Example" } }, editorial: { decision: "release", reason: "Approved by the board." } }],
    tasks: [{ id: 1, run_id: id, role: "analyst", title: "Review the evidence", status: "done", result: { answer: result.answer } }],
    events: [{ run_id: id, message: "Both checks passed.", created_at: now }], sources: result.sources,
  };
}

async function fixture(t, { width = 1360, run = "", data = state(), touch = width < 600 } = {}) {
  const page = await browser.newPage({ viewport: { width, height: 880 }, isMobile: touch, hasTouch: touch });
  page.setDefaultTimeout(5000);
  const errors = [];
  t.after(async () => { await page.close(); assert.deepEqual(errors, []); });
  page.on("pageerror", error => errors.push(error.message));
  const files = { "/": "index.html", "/syscoin-mark.svg": "syscoin-mark.svg", "/dashboard.js": "dashboard.js", "/dashboard.css": "dashboard.css" };
  const app = { page, data, status: 200, posts: [], failOnce: false, asks: [],
    async ask() { return { json: { answer: null, source: null } }; },
    async refresh() {
      const res = page.waitForResponse(response => new URL(response.url()).pathname === "/api/state");
      await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
      await res;
      await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    },
    async shot(name) {
      if (process.env.DASHBOARD_SHOTS) await page.screenshot({ path: path.join(process.env.DASHBOARD_SHOTS, name + ".png") });
    } };
  await page.context().route("**/*", async route => {
    const req = route.request();
    const url = new URL(req.url());
    if (url.origin !== base) { errors.push(url.origin); return route.abort(); }
    const file = files[url.pathname];
    if (file) return route.fulfill({ path: path.join(__dirname, "../web", file) });
    if (url.pathname === "/api/state") return route.fulfill({ status: app.status, json: data });
    if (url.pathname === "/api/ask" && req.method() === "POST") {
      app.asks.push(req.postDataJSON());
      const reply = await app.ask();
      return reply ? route.fulfill(reply) : route.abort();
    }
    if (url.pathname.startsWith("/api/runs") && req.method() === "POST") {
      app.posts.push({ url: url.pathname, body: req.postDataJSON() });
      if (app.failOnce) { app.failOnce = false; return route.abort(); }
      return route.fulfill({ json: { id, stopped: true, saved: true } });
    }
    errors.push(url.href);
    return route.abort();
  });
  await page.goto(base + (run ? "/?run=" + run + "#runs" : "/"));
  await page.locator('#connection[data-state="ready"]').waitFor({ state: "attached" });
  return app;
}

async function fits(page) {
  assert.ok(await page.evaluate(() => document.body.scrollWidth <= innerWidth), "no horizontal overflow");
}

test("overview, current work, monitoring and source receipts on desktop and mobile", async t => {
  for (const width of [1360, 768, 390, 320]) {
    const touch = width <= 768;
    const app = await fixture(t, { width, touch });
    const { page, data } = app;
    await fits(page);
    await app.shot("dashboard-" + width);
    assert.match(await page.locator("#now-status").innerText(), /No research/);
    assert.match(await page.locator("#owner-inbox").innerText(), /155 new/);
    assert.equal(await page.locator("#run-list .outreach-link").count(), 2);
    assert.equal(await page.locator("#outreach").getAttribute("href"), "/outreach/");
    await page.locator("#topic").fill("My unsent question");
    data.attention.unread = 1;
    await app.refresh();
    assert.equal(await page.locator("#topic").inputValue(), "My unsent question");
    assert.equal(await page.evaluate(() => document.activeElement.id), "topic");
    await page.locator("#network summary").click();
    await page.locator("#development > summary").click();
    await page.getByText("Documented plans and status").click();
    assert.match(await page.locator("#network").innerText(), /sample.example/);
    assert.match(await page.locator("#development").innerText(), /Stale documentation/);
    await fits(page);
    await page.locator('[data-filter="reviewed"]').click();
    assert.equal(await page.locator("#run-list .work").count(), 2);
    await page.locator('#run-list [data-run="' + id + '"]').click();
    assert.equal(await page.locator("#run-links .outreach-link").getAttribute("href"), "/outreach/?run=" + id);
    assert.match(await page.locator("#answer").innerText(), /digest/);
    await fits(page);
    await app.shot("answer-" + width);
    await page.getByText("How the swarm reached this conclusion").click();
    const citation = page.getByRole("button", { name: "Show evidence 1" });
    if (touch) {
      const box = await citation.boundingBox();
      assert.ok(box.width >= 44 && box.height >= 44, "citation is a full touch target");
      await citation.tap();
      const action = await page.locator("#run-links .outreach-link").boundingBox();
      assert.ok(action.y >= 0 && action.y + action.height <= page.viewportSize().height && action.height >= 44);
      const evidence = await page.locator(".receipts summary").first().boundingBox();
      assert.ok(evidence.y >= action.y + action.height && evidence.y < page.viewportSize().height);
    } else await citation.click();
    await page.getByText("Read in context").click();
    await app.refresh();
    assert.ok(await page.getByText("Pinned version ↗").isVisible());
    assert.ok(await page.getByText("A copy is required.", { exact: false }).isVisible());
    await page.locator("#assignments > summary").click();
    await fits(page);
    await page.locator(".back-bar [data-home]").first().click();
    assert.equal(await page.locator("#topic").inputValue(), "My unsent question");
    assert.equal(app.posts.length, 0);
  }
});

test("ambiguous send retries the same investigation, steering survives polls and stopping requires confirmation", async t => {
  const app = await fixture(t);
  const { page, data } = app;
  const run = data.runs[0];
  const question = "Check the scope of the activation claim " + "x".repeat(300);
  await page.locator("#topic").fill(question);
  app.failOnce = true;
  await page.locator("#submit-run").click();
  await page.locator("#form-error").waitFor();
  assert.equal(await page.locator("#topic").inputValue(), question);
  Object.assign(run, { topic: question, status: "running", done: 1, result: null });
  Object.assign(data.tasks[0], { status: "running", result: null });
  await page.locator("#submit-run").click();
  await page.locator("#steer-body").waitFor();
  await app.shot("running");
  assert.deepEqual(app.posts[0], app.posts[1]);
  assert.match(app.posts[0].body.request_id, /^[a-f0-9]{32}$/);
  assert.equal(app.posts[0].body.presentation_format, "investigation");
  assert.equal(app.posts[0].body.count, 6);
  await page.locator("#steer-body").fill("Check the public release date.");
  run.done = 2;
  await app.refresh();
  assert.equal(await page.evaluate(() => document.activeElement.id), "steer-body");
  await page.locator("#steer").click();
  await page.getByText("Saved for the next step.").waitFor();
  assert.equal(app.posts[2].url, "/api/runs/steer");
  await page.locator("#stop").click();
  await page.locator("#cancel-stop").click();
  assert.equal(app.posts.length, 3);
  await page.locator("#stop").click();
  await page.locator("#confirm-stop").click();
  await page.getByText("Stopped.", { exact: true }).waitFor();
  assert.deepEqual(app.posts[3], { url: "/api/runs/stop", body: { id } });
  await page.locator("#steer-body").fill("Unsent draft");
  run.status = "cancelled";
  await app.refresh();
  assert.ok(await page.locator("#steer").isDisabled());
  assert.equal(await page.locator("#steer-body").inputValue(), "Unsent draft");
});

test("an unresolved question can be refined without sending or overwriting existing work", async t => {
  const data = state();
  Object.assign(data.runs[0], { status: "unresolved", outreach_eligible: false });
  const { page, posts } = await fixture(t, { run: id, data });
  const refine = page.getByRole("button", {name: "Refine this question →"});
  await refine.click();
  assert.equal(await page.locator("#topic").inputValue(), data.runs[0].topic);
  assert.equal(await page.locator("#format").inputValue(), "investigation");
  await page.locator("#topic").fill("My next question");
  await page.goBack();
  page.once("dialog", d => d.dismiss());
  await refine.click();
  assert.equal(await page.locator("#topic").inputValue(), "My next question");
  assert.equal(posts.length, 0);
});

test("do not promote disputed, held or demo work, even if the selection was previously visible", async t => {
  const data = state();
  const run = data.runs[0];
  run.status = "unresolved";
  run.result.sources.push({id: "extra", title: "Uncited report", url: "https://example.org/extra"});
  run.result.evidence.push({id: "E2", source_id: "extra", quote: "Ignored"});

  run.result.reviewed = false;
  run.result.reviews[0] = { focus: "Evidence", verdict: "revise", note: "Deployment was not established." };
  const app = await fixture(t, { run: id, data });
  const { page } = app;
  assert.match(await page.locator("#answer").innerText(), /Changes requested/);
  assert.doesNotMatch(await page.locator("#answer").innerText(), /digest|Uncited report/);
  assert.equal(await page.locator('#answer [aria-label="Copy answer"]').count(), 0);
  assert.equal(await page.locator("#run-links .outreach-link").count(), 0);
  run.result.reviewed = true;
  await app.refresh();
  assert.match(await page.locator("#answer").innerText(), /What we know/);
  assert.equal(await page.locator("#run-links .outreach-link").count(), 0);
  run.status = "answered";
  run.outreach_eligible = false;
  await app.refresh();
  assert.equal(await page.locator("#run-links .outreach-link").count(), 0);
  data.runs.shift();
  await app.refresh();
  assert.equal(await page.locator("#answer").textContent(), "");
  assert.match(await page.locator("#run-missing").innerText(), /unavailable/);
  data.runs[1].mode = "demo";
  await app.refresh();
  assert.equal(await page.locator(".outreach-link").count(), 0);
});

test("offline state is explicit, automatic recovery preserves text and live mode never becomes demo", async t => {
  const app = await fixture(t);
  const { page, data } = app;
  await page.locator("#topic").fill("Explain the two networks.");
  app.status = 503;
  await app.refresh();
  assert.ok(await page.locator("#offline").isVisible());
  assert.ok(await page.locator("#submit-run").isDisabled());
  app.status = 200;
  data.config.openai_available = false;
  await page.locator("#retry").click();
  await page.locator("#offline").waitFor({ state: "hidden" });
  assert.ok(await page.locator("#submit-run").isEnabled());
  assert.equal(await page.locator("#format").inputValue(), "investigation");
  await page.locator("#submit-run").click();
  await page.locator("#form-error").waitFor();
  assert.equal(app.posts.length, 0);
  assert.deepEqual(app.asks, [{ topic: "Explain the two networks." }]);
  await page.locator("#format").selectOption("demo");
  await page.locator("#submit-run").click();
  await page.locator("#run-detail").waitFor();
  const { request_id, ...payload } = app.posts[0].body;
  assert.match(request_id, /^[a-f0-9]{32}$/);
  assert.deepEqual(payload, { topic: "Explain the two networks.", count: 6, mode: "demo" });
});

test("network warnings come first and stale sources remain clearly marked", async t => {
  const data = state();
  data.operations.summary = "3 of 3 RPCs responding · zkSYS head advancing · Inbound USDC paused · 4 operator signals missing";
  data.operations.checks.push(
    { id: "validators", label: "Bridge validators", status: "unavailable", source: "operator-health.json", detail: "No operator report." },
    { id: "bridge_routes", label: "Inbound pause flags", status: "warning", detail: "USDC paused.", source: "sample.example" });
  data.research_feed.items.unshift({ project: "Bitcoin Core", title: "Upstream change", upstream: true, kind: "open", at: now, url: "https://example.org/pr" });
  data.research_feed.status = "stale";
  data.research_feed.items.forEach(item => { item.stale = true; });
  const app = await fixture(t, { data, width: 768 });
  const { page } = app;
  await page.locator("nav > .pulse-link").click();
  assert.equal(new URL(page.url()).hash, "#pulse");
  await page.locator("#network > summary").click();
  await page.locator("#development > summary").click();
  assert.match(await page.locator("#network-summary .caution").innerText(), /USDC paused/);
  assert.match(await page.locator("#network-details h3").first().innerText(), /pause/);
  assert.match(await page.locator("#network-details").innerText(), /Local operator report/);
  assert.match(await page.locator("#feed-when").innerText(), /Stale/);
  assert.match(await page.locator("#feed-summary").innerText(), /Stale/);
  await page.getByText("Upstream activity").click();
  data.research_feed.last_checked += 2;
  await app.refresh();
  assert.ok(await page.locator("#feed-details").getByText("Upstream change", { exact: false }).isVisible());
  await fits(page);
  await app.shot("pulse-tablet");
});

test("retry, expiration and completion update automatically without replacing a draft", async t => {
  const data = state();
  const run = data.runs[0];
  const result = run.result;
  Object.assign(run, { status: "queued", done: 1, result: null });
  Object.assign(data.tasks[0], { status: "queued", attempts: 1, error: "Waiting for capacity.", available_at: now + 180 });
  data.health.active_runs = 1;
  const app = await fixture(t, { data });
  const { page } = app;
  assert.match(await page.locator("#active-list").innerText(), /Retry scheduled/);
  await page.locator("#active-list .open-work").click();
  assert.match(await page.locator("#run-problem").innerText(), /capacity/);
  run.status = "running";
  Object.assign(data.tasks[0], { status: "running", lease_until: now - 2 });
  await app.refresh();
  assert.match(await page.locator("#progress").innerText(), /expired/);
  await page.locator("#steer-body").fill("Please check the exact release.");
  Object.assign(run, { status: "answered", done: 6, result });
  data.health.active_runs = 0;
  data.tasks[0].status = "done";
  await page.locator("#answer h2").first().waitFor({ timeout: 2100 });
  assert.equal(await page.locator("#steer-body").inputValue(), "Please check the exact release.");
  assert.equal(await page.evaluate(() => document.activeElement.id), "steer-body");
  await page.goBack();
  await page.locator("#overview").waitFor();
  assert.ok(await page.locator("#active").isHidden());
  await page.goForward();
  await page.locator("#run-detail").waitFor();
  assert.match(await page.locator("#answer").innerText(), /digest/);
});

test("an editorial revision has a single recent row, with the original and captions still accessible", async t => {
  const data = state();
  const revision = data.runs[2];
  const parent = "e".repeat(32);
  revision.editorial_parent = parent;
  data.runs.push({ ...revision, id: parent, editorial_parent: null, editorial: { decision: "revise", reason: "Check sources.", child_run_id: lesson } });
  const app = await fixture(t, { data, width: 320 });
  const { page } = app;
  assert.equal(await page.locator("#run-list .work").count(), 3);
  await page.getByText("One hash, two networks", { exact: true }).click();
  await page.getByText("Social captions").click();
  assert.match(await page.locator("#publication").innerText(), /Example/);
  await page.getByText("View original").click();
  assert.match(await page.locator("#editorial-body").innerText(), /Check sources/);
  await page.getByText("View revision").click();
  assert.equal(new URL(page.url()).searchParams.get("run"), lesson);
  await fits(page);
  await page.locator(".back-bar [data-home]").first().click();
  await page.locator("#format").selectOption("lesson");
  await page.locator("#settings").click();
  await page.locator("#count").fill("14");
  await page.locator("#topic").fill("Explain one hash");
  await page.locator("#submit-run").click();
  await page.locator("#run-detail").waitFor();
  const { request_id, ...payload } = app.posts[0].body;
  assert.match(request_id, /^[a-f0-9]{32}$/);
  assert.deepEqual(payload, { topic: "Explain one hash", mode: "openai", count: 14 });
});

test("network and project answers use cached updates, retain the submitted question and offer explicit deeper research", async t => {
  for (const width of [1240, 390, 320]) {
    const app = await fixture(t, { width });
    const { page, data } = app;
    const topic = "Is the zkSYS testnet advancing?";
    app.ask = async () => ({ json: { answer: "The head advanced by 12 blocks.\nThe sequencer process has no separate report.", source: "operations" } });
    await page.locator("#topic").fill(topic);
    await page.locator("#submit-run").click();
    await page.locator("#instant").waitFor();
    assert.equal(await page.locator("#instant-question").textContent(), topic);
    assert.match(await page.locator("#instant-when").innerText(), /Network update.*Answered/);
    assert.equal(await page.locator("#topic").inputValue(), "");
    assert.deepEqual(app.asks, [{ topic }]);
    assert.equal(app.posts.length, 0);
    await fits(page);
    await app.shot("quick-" + width);
    await page.locator("#instant-source").click();
    assert.equal(new URL(page.url()).hash, "#pulse");
    assert.ok(await page.locator("#network-details").isVisible());
    await page.locator("#dismiss").click();
    assert.ok(await page.locator("#instant").isHidden());
    const followup = "What changed in Core?";
    app.ask = async () => ({ json: { answer: "A new release is available. https://example.org/release", source: "research" } });
    await page.locator("#settings").click();
    await page.locator("#count").fill("12");
    await page.locator("#topic").fill(followup);
    await page.locator("#submit-run").click();
    await page.locator("#instant").waitFor();
    assert.equal(await page.locator("#instant-answer a").getAttribute("href"), "https://example.org/release");
    assert.equal(app.posts.length, 0);
    await page.locator("#topic").fill("A different draft");
    await app.refresh();
    assert.equal(await page.locator("#instant-question").textContent(), followup);
    for (const format of ["demo", "lesson"]) {
      await page.selectOption("#format", format);
      assert.ok(await page.isHidden("#deeper"));
      assert.ok(await page.isDisabled("#deeper"));
      await page.locator("#deeper").dispatchEvent("click");
      assert.equal(app.posts.length, 0);
    }
    await page.selectOption("#format", "investigation");
    assert.ok(await page.isEnabled("#deeper"));
    await page.locator("#count").fill("1");
    await page.locator("#deeper").click();
    assert.equal(app.posts.length, 0);
    assert.match(await page.locator("#form-error").innerText(), /2 to 12/);
    await page.locator("#count").fill("2");
    await page.locator("#deeper").click();
    await page.locator("#run-detail").waitFor();
    assert.equal(app.posts.length, 1);
    const { request_id, ...payload } = app.posts[0].body;
    assert.match(request_id, /^[a-f0-9]{32}$/);
    assert.deepEqual(payload, { topic: followup, mode: "openai", count: 2, presentation_format: "investigation" });
    await page.locator(".back-bar [data-home]").first().click();
    assert.equal(await page.locator("#topic").inputValue(), "A different draft");
    data.config.openai_available = false;
    await app.refresh();
    await page.locator("#submit-run").click();
    await page.locator("#instant").waitFor();
    assert.ok(await page.locator("#deeper").isHidden());
    assert.equal(app.posts.length, 1);
  }
});

test("a broken local lookup cannot silently launch live work", async t => {
  const app = await fixture(t);
  const { page } = app;
  const topic = "Is the network healthy?";
  await page.locator("#topic").fill(topic);
  for (const reply of [null, { status: 503, json: { error: "Unavailable" } }, { json: {} },
    { json: { answer: null, source: "operations" } }, { json: { answer: "", source: null } }]) {
    app.ask = async () => reply;
    await page.locator("#submit-run").click();
    await page.locator("#instant").waitFor();
    assert.equal(await page.locator("#topic").inputValue(), topic);
    assert.equal(app.posts.length, 0);
    assert.match(await page.locator("#instant-when").innerText(), /No research started/);
    await page.locator("#dismiss").click();
  }
  app.ask = async () => null;
  await page.locator("#submit-run").click();
  await page.locator("#deeper").click();
  await page.locator("#run-detail").waitFor();
  assert.equal(app.posts.length, 1);
  assert.equal(app.posts[0].body.topic, topic);
});

test("a lost lesson or demo response retries with the same receipt after reload, then allows a fresh request", async t => {
  for (const format of ["lesson", "demo"]) {
    const app = await fixture(t);
    const { page } = app;
    const topic = "What do Syscoin nodes check?";
    const send = async () => {
      await page.locator("#format").selectOption(format);
      await page.locator("#topic").fill(topic);
      await page.locator("#submit-run").click();
    };
    app.failOnce = true;
    await send();
    await page.locator("#form-error").waitFor();
    assert.ok(!(await page.evaluate(() => JSON.stringify(sessionStorage))).includes(topic));
    await page.reload();
    await send();
    await page.locator("#run-detail").waitFor();
    assert.deepEqual(app.posts[0], app.posts[1]);
    assert.match(app.posts[0].body.request_id, /^[0-9a-f]{32}$/);
    await page.locator(".back-bar [data-home]").first().click();
    await send();
    await page.locator("#run-detail").waitFor();
    assert.notEqual(app.posts[2].body.request_id, app.posts[0].body.request_id);
    assert.deepEqual(app.asks, []);
  }
});

test("a pinned old run remains selected as newer work arrives", async t => {
  const data = state();
  for (let i = 1; i <= 12; i++) data.runs.unshift({ ...data.runs[0], id: String(i).padStart(32, "0"), updated_at: now + i,
    topic: "Later work " + i, result: null, status: "closed" });
  const app = await fixture(t, { run: id, data });
  const { page } = app;
  assert.match(await page.locator("#run-heading").innerText(), /recover a file/);
  data.runs.unshift({ ...data.runs[0], id: "f".repeat(32), topic: "Another question", updated_at: now + 60 });
  await app.refresh();
  assert.match(await page.locator("#run-heading").innerText(), /recover a file/);
  assert.equal(await page.locator("#run-links .outreach-link").getAttribute("href"), "/outreach/?run=" + id);
});

test("a pending Codex probe keeps local questions available without asking for a new sign-in", async t => {
  const data = state();
  const reason = "Checking the local Codex allowance.";
  Object.assign(data.config, { openai_available: false, provider_status: { auth: "checking", available: false, reason } });
  const app = await fixture(t, { data });
  const { page } = app;
  assert.equal(await page.locator("#mode-hint").innerText(), reason);
  await page.locator("#topic").fill("Which network can verify this commitment?");
  await page.locator("#submit-run").click();
  await page.locator("#form-error").waitFor();
  assert.doesNotMatch(await page.locator("#form-error").innerText(), /sign in|set up/i);
  assert.equal(app.posts.length, 0);
  Object.assign(data.config, { openai_available: true, provider_status: { auth: "chatgpt", available: true } });
  await app.refresh();
  assert.match(await page.locator("#mode-hint").innerText(), /your Codex plan/);
  assert.equal(app.posts.length, 0);
  await page.locator("#submit-run").click();
  await page.locator("#run-detail").waitFor();
  assert.equal(app.posts.length, 1);
});
