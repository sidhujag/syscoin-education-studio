// node --test tests/outreach_ui.cjs with playwright-core on NODE_PATH. All requests are intercepted.
const { test, before, after } = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const { chromium } = require("playwright-core");
const origin = "http://localhost:39809", run = "a".repeat(32), other = "b".repeat(32);
const archived = "c".repeat(32), pending = "d".repeat(32);
let browser;
before(async () => { browser = await chromium.launch({ headless: true, executablePath: process.env.CHROME_PATH }); });
after(async () => browser?.close());

function campaign(id, run_id, status = "approved") {
  return { id, run_id, status, created_at: 1786420000, channels: ["x"], sources: [], evidence: [],
    pieces: [{ channel: "x", revision: 1, status, text: "Selected draft " + id, title: "",
      body: "What can one hash prove?", slides: [], evidence_ids: [] }] };
}

async function desk(t, search, width = 1280, config = {}) {
  const page = await browser.newPage({ viewport: { width, height: 850 } });
  const errors = [], reads = [], recent = Array.from({ length: 20 }, (_, i) => campaign(i.toString(16).padStart(32, "0"), run));
  const old = campaign(archived, run), review = campaign(pending, other, "review");
  page.setDefaultTimeout(6000);
  page.on("pageerror", e => errors.push(e.message));
  t.after(async () => { await page.close(); assert.deepEqual(errors, []); });
  await page.addInitScript(() => Object.defineProperty(navigator, "clipboard", {
    value: { writeText: async value => { window.copied = value; } },
  }));
  const files = ["/media-art.css", "/media-art.js", "/outreach.css", "/outreach.js", "/syscoin-mark.svg"];
  await page.context().route("**/*", route => {
    const request = route.request(), url = new URL(request.url());
    if (url.origin === origin && request.method() === "GET") {
      if (url.pathname === "/outreach/" || files.includes(url.pathname)) {
        return route.fulfill({ path: path.join(__dirname, "../web", url.pathname === "/outreach/" ? "outreach.html" : url.pathname) });
      }
      if (url.pathname === "/api/outreach") {
        const query = Object.fromEntries(url.searchParams);
        reads.push(query);
        if (query.set === "invalid") return route.fulfill({ status: 400, json: { error: "Invalid set." } });
        // Only a direct set lookup can reach an archived set outside the newest 20.
        const rows = [...recent, review];
        if (query.set === archived) rows.push(old);
        return route.fulfill({ json: {
          runs: [{ id: other, topic: "Other research", eligible: true, outreach_status: review.status === "review" ? "review" : "active" },
            { id: run, topic: "Selected investigation", eligible: true }],
          campaigns: rows.filter(item => !query.run || item.run_id === query.run),
          channels: [{ id: "x", label: "X", max_chars: 220 }, { id: "instagram", label: "Instagram", max_chars: 1400 },
            { id: "telegram", label: "Telegram", max_chars: 1800 }], model_available: true, model_configured: true, ...config,
        } });
      }
    }
    errors.push(request.method() + " " + url.href);
    return route.abort();
  });
  await page.goto(origin + "/outreach/" + search);
  await page.locator("#loading").waitFor({ state: "hidden" });
  return { page, old, review, reads };
}

test("an old set link resolves its own run and rechecks both IDs before export", async t => {
  const { page, old, reads } = await desk(t, "?set=" + archived, 360);
  assert.deepEqual(reads[0], { set: archived });
  assert.equal(await page.inputValue("#run"), run);
  assert.equal(await page.inputValue("#campaign"), archived);
  assert.equal(await page.textContent(".preview"), old.pieces[0].text);
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth === innerWidth));
  await page.getByRole("button", { name: "Copy text" }).click();
  await page.waitForFunction(() => window.copied);
  assert.equal(await page.evaluate(() => window.copied), old.pieces[0].text);
  assert.deepEqual(reads.at(-1), { run, set: archived });
  Object.assign(old, { status: "blocked", pieces: [], channels: [] });
  await page.evaluate(() => { window.copied = null; });
  await page.getByRole("button", { name: "Copy text" }).click();
  await page.locator("#hold").waitFor();
  assert.equal(await page.evaluate(() => window.copied), null);
  assert.equal(await page.locator(".preview").count(), 0);
});

test("a manager run link stays on that investigation while an older review is available elsewhere", async t => {
  const { page, reads } = await desk(t, "?run=" + run);
  assert.deepEqual(reads[0], { run });
  assert.equal(await page.inputValue("#run"), run);
  assert.equal(await page.getAttribute("footer .dashboard", "href"), "/?run=" + run);
  assert.equal(await page.getAttribute(".brand", "href"), "/");
  assert.equal(await page.getByRole("link", { name: "Dashboard", exact: true }).getAttribute("href"), "/");
  assert.equal(await page.locator("#run option").first().textContent(), "Your review · Other research");
  await page.selectOption("#run", other);
  await page.getByRole("button", { name: "Approve draft" }).waitFor();
  assert.equal(await page.inputValue("#campaign"), pending);
  assert.deepEqual(reads.at(-1), { run: other });
});

test("the estimate and prepare button stay in reach as channel selections change", async t => {
  for (const [width, height, provider] of [[1440, 768, "api"], [768, 820, "codex"], [320, 680, "api"]]) {
    const { page } = await desk(t, "?run=" + run + "&set=new", width, { model_provider: provider, campaigns: [] });
    await page.setViewportSize({ width, height });
    const cost = page.locator("#cost"), submit = page.locator("#create");
    assert.ok(await submit.isDisabled());
    assert.ok(await cost.isHidden());
    const options = page.locator("#channels input");
    await options.nth(0).check();
    assert.match(await cost.innerText(), /^2 planned model calls/);
    await options.nth(1).check();
    assert.match(await cost.innerText(), /^4 planned model calls/);
    assert.match(await cost.innerText(), provider === "api" ? /API credits/ : /Codex plan/);
    assert.match(await cost.innerText(), /rechecks and length fixes can add calls/);
    assert.ok(await submit.isEnabled());
    for (const target of [submit, cost]) {
      const rect = await target.boundingBox();
      assert.ok(rect.y >= 0 && rect.y + rect.height <= height, "visible before submitting at " + width);
    }
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    await options.nth(1).uncheck();
    await options.nth(0).uncheck();
    assert.ok(await submit.isDisabled());
    assert.ok(await cost.isHidden());
  }
});

test("paused drafting explains the provider charge before queuing and setup remains required", async t => {
  for (const configured of [true, false]) {
    const { page } = await desk(t, "?run=" + run + "&set=new", 320, {
      model_configured: configured, model_available: false, model_provider: "codex", campaigns: [],
    });
    await page.locator("#channels input").first().check();
    assert.equal(await page.isEnabled("#create"), configured);
    assert.equal(await page.isVisible("#cost"), configured);
    assert.match(await page.innerText("#model"), configured ? /paused/ : /Set up/);
    if (configured) {
      assert.equal(await page.innerText("#create"), "Queue draft");
      assert.match(await page.innerText("#cost"), /Codex plan/);
    }
  }
});

test("an older pending set takes priority over the latest 20 archived drafts", async t => {
  const { page, review } = await desk(t, "");
  assert.equal(await page.inputValue("#campaign"), pending);
  await page.getByRole("button", { name: "Edit draft" }).click();
  await page.fill("textarea[name=body]", "My unsaved changes");
  review.pieces[0].revision++;
  await page.click("#refresh");
  await page.locator("#stale").waitFor();
  assert.equal(await page.inputValue("textarea[name=body]"), "My unsaved changes");
  assert.ok(await page.isDisabled("#save"));
});

test("a mismatched run and set never opens an unrelated draft", async t => {
  const { page, reads } = await desk(t, "?run=" + other + "&set=" + archived);
  assert.deepEqual(reads[0], { run: other, set: archived });
  assert.ok(await page.isVisible("#missing"));
  assert.equal(await page.locator(".preview").count(), 0);
  assert.equal(await page.inputValue("#run"), other);
});

test("a background check remains visible beyond the finished archive limit", async t => {
  const { page, reads, review } = await desk(t, "");
  review.status = review.pieces[0].status = "checking";
  review.progress = "Checking X";
  await page.goto(origin + "/outreach/");
  await page.locator("#progress").waitFor();
  assert.match(await page.textContent("#progress"), /Checking X/);
  await Promise.all([page.waitForResponse(r => r.url().includes("/api/outreach")), page.click("#refresh")]);
  assert.deepEqual(reads.at(-1), { run: other, set: pending });
});

test("invalid links offer a way back without selecting another set", async t => {
  const { page } = await desk(t, "?set=invalid");
  assert.match(await page.textContent("#offline"), /link is invalid/);
  assert.equal(await page.getAttribute("#offline a", "href"), "/outreach/");
  assert.ok(await page.isHidden("#desk"));
});

test("a failed check preserves other channels' approvals and carousel exports", async t => {
  const { page, review, reads } = await desk(t, "?set=" + pending);
  const x = review.pieces[0], updates = [];
  Object.assign(review, { status: "failed", error: "Telegram check failed", can_retry: true,
    channels: ["x", "instagram", "telegram"], sources: [{ id: "ref", title: "Reference", url: "https://example.org/" }],
    evidence: [{ id: "E", source_id: "ref", quote: "Each chain has its own target." }] });
  review.pieces.push({ ...x, channel: "instagram", status: "approved", evidence_ids: ["E"],
    slides: ["Mining work", "Two targets", "Separate checks"].map(title => ({ title, body: x.body, evidence_ids: ["E"] })) },
    { ...x, channel: "telegram", status: "checking" });
  await page.route(origin + "/api/outreach/update", route => {
    const data = route.request().postDataJSON();
    updates.push(data);
    if (data.action === "approve") x.status = "approved";
    return route.fulfill({ json: { id: pending } });
  });
  const button = name => page.getByRole("button", { name, exact: true });
  await page.click("#refresh");
  await page.getByText(review.error).waitFor();
  assert.equal(await button("Edit draft").count(), 0);
  await button("Approve draft").click();
  await button("Copy text").waitFor();
  assert.deepEqual(updates, [{ id: pending, action: "approve", channel: "x", revision: 1 }]);
  assert.ok(await page.getByText(review.error).isVisible());
  assert.ok(await button("Try again").isEnabled());
  assert.ok(await button("Cancel set").isEnabled());
  await button("Copy text").click();
  await page.waitForFunction(() => window.copied);
  assert.equal(await page.evaluate(() => window.copied), x.text);
  await page.locator(".row").filter({ hasText: "Telegram" }).click();
  assert.equal(await page.locator("#detail .actions button").count(), 0);
  await page.locator(".row").filter({ hasText: "Instagram" }).click();
  assert.equal(await button("Edit draft").count(), 0);
  await page.locator(".ma-zip:enabled").waitFor();
  const before = reads.length;
  const [download] = await Promise.all([page.waitForEvent("download", { timeout: 20000 }), page.click(".ma-png")]);
  assert.equal(download.suggestedFilename(), "syscoin-slide-01.png");
  assert.ok(reads.length > before);
  assert.deepEqual(reads.at(-1), { run: other, set: pending });
});

async function refreshDesk(page) {
  const result = page.waitForResponse(response => new URL(response.url()).pathname === "/api/outreach");
  await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
  await result;
  await page.evaluate(() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done))));
}

test("an unsaved X edit survives a failed Telegram recheck, reconnect and retry", async t => {
  const { page, review } = await desk(t, "?set=" + pending, 360);
  const x = review.pieces[0], telegram = { ...x, channel: "telegram" }, updates = [];
  review.channels.push("telegram");
  review.pieces.push(telegram);
  review.evidence.push({ id: "A", source_id: "ref", quote: "The data can be checked." });
  x.evidence_ids = ["A"];
  await page.route(origin + "/api/outreach/update", route => {
    const data = route.request().postDataJSON();
    updates.push(data);
    if (data.action === "retry") review.status = "checking";
    return route.fulfill({ json: { id: pending } });
  });
  await refreshDesk(page);
  const button = name => page.getByRole("button", { name, exact: true });
  await button("Edit draft").click();
  const body = page.locator("textarea[name=body]");
  const typed = "Keep my own work through the independent Telegram check.";
  await body.fill(typed);
  await body.evaluate(el => el.setSelectionRange(8, 12));
  review.status = telegram.status = "checking";
  telegram.revision++;
  await refreshDesk(page);
  assert.ok(await page.isDisabled("#save"));
  review.status = "failed";
  review.error = "Telegram check failed.";
  review.can_retry = true;
  await refreshDesk(page);
  assert.equal(await body.count(), 1, "other channel failure must leave this editor intact");
  assert.equal(await body.inputValue(), typed);
  assert.deepEqual(await body.evaluate(el => [el === document.activeElement, el.selectionStart, el.selectionEnd]), [true, 8, 12]);
  assert.ok(await page.isDisabled("#save"));
  assert.ok(await page.isChecked("input[name=refs]"));
  assert.equal(await button("Approve draft").count(), 0);
  assert.equal(await button("Copy text").count(), 0);
  await page.locator("#detail form").evaluate(el => el.requestSubmit());
  assert.deepEqual(updates, []);
  await page.route("**/api/outreach?*", route => route.fulfill({ status: 503, json: { error: "Try later" } }), { times: 1 });
  await refreshDesk(page);
  assert.ok(await page.isVisible("#offline"));
  assert.equal(await body.inputValue(), typed);
  await refreshDesk(page);
  await button("Try again").click();
  await page.locator("#progress .busy").waitFor();
  assert.equal(await body.inputValue(), typed);
  review.status = telegram.status = "review";
  await refreshDesk(page);
  assert.equal(await body.inputValue(), typed);
  assert.ok(await page.isEnabled("#save"));
  assert.deepEqual(updates, [{ action: "retry", id: pending }]);
  await button("Save and recheck").click();
  await button("Edit draft").waitFor();
  assert.deepEqual(updates[1], { id: pending, action: "edit", channel: "x", revision: 1,
    title: "", body: typed, evidence_ids: ["A"], slides: [] });
});

test("a hold detaches the editor and only the original draft can resume it", async t => {
  const { page, review } = await desk(t, "?set=" + pending, 320);
  const x = review.pieces[0];
  x.evidence_ids = ["E"];
  review.evidence.push({ id: "E", source_id: "ref", quote: "Only this source supports the draft." });
  await refreshDesk(page);
  const button = name => page.getByRole("button", { name, exact: true });
  await button("Edit draft").click();
  const value = "My local sentence stays here until I decide.";
  await page.fill("textarea[name=body]", value);
  const original = { ...review };
  Object.assign(review, { status: "blocked", pieces: [], channels: [], evidence: [] });
  await refreshDesk(page);
  assert.ok(await page.isVisible("#hold"));
  assert.ok(await page.isVisible("#paused-edit"));
  assert.equal(await page.locator("#detail textarea, #detail blockquote, #save, .preview").count(), 0);
  assert.equal(await button("Copy text").count(), 0);
  assert.ok(await page.isDisabled("#run"));
  assert.ok(await page.isDisabled("#campaign"));
  Object.assign(review, original);
  await refreshDesk(page);
  assert.equal(await page.inputValue("textarea[name=body]"), value);
  assert.ok(await page.isEnabled("#save"));
  assert.ok(await page.isHidden("#paused-edit"));
  // A new approval arrives after the last poll and before the save is clicked.
  x.status = review.status = "approved";
  await button("Save and recheck").click();
  await page.locator("#stale").waitFor();
  assert.match(await page.innerText("#stale"), /changed elsewhere/);
  assert.equal(await page.inputValue("textarea[name=body]"), value);
  assert.ok(await page.isDisabled("#save"));
  assert.equal(await button("Copy text").count(), 0);
  await button("Discard edits").click();
  assert.equal(await page.innerText(".preview"), x.text);
  assert.ok(await button("Copy text").isEnabled());
  await button("Edit draft").click();
  await page.fill("textarea[name=body]", "Different unsaved words.");
  Object.assign(review, { status: "blocked", pieces: [], channels: [], evidence: [] });
  await refreshDesk(page);
  await button("Discard edits").click();
  assert.ok(await page.isEnabled("#run"));
  assert.ok(await page.isHidden("#paused-edit"));
  Object.assign(review, original);
  await refreshDesk(page);
  assert.equal(await page.locator("#detail textarea").count(), 0);
  assert.ok(await page.isVisible(".preview"));
});

test("a provider switch blocks editing and retries but leaves approvals intact", async t => {
  const config = { model_provider: "api" };
  const { page, review } = await desk(t, "?set=" + pending, 390, config);
  const button = name => page.getByRole("button", { name, exact: true });
  review.provider = "codex";
  await refreshDesk(page);
  assert.match(await page.innerText("#progress"), /Switch back to Codex/);
  assert.equal(await button("Edit draft").count(), 0);
  assert.ok(await button("Approve draft").isEnabled());
  config.model_provider = "codex";
  await refreshDesk(page);
  await button("Edit draft").click();
  await page.fill("textarea[name=body]", "Preserve this while the provider changes.");
  config.model_provider = "api";
  await refreshDesk(page);
  assert.ok(await page.isDisabled("#save"));
  assert.match(await page.innerText("#stale"), /original provider/);
  config.model_provider = "codex";
  await refreshDesk(page);
  assert.ok(await page.isEnabled("#save"));
  assert.match(await page.inputValue("textarea[name=body]"), /Preserve this/);
  await button("Discard edits").click();
  review.pieces[0].status = "approved";
  review.status = "failed";
  review.can_retry = true;
  config.model_provider = "api";
  await refreshDesk(page);
  assert.equal(await button("Try again").count(), 0);
  assert.ok(await button("Copy text").isEnabled());
  config.model_provider = "codex";
  await refreshDesk(page);
  assert.ok(await button("Try again").isEnabled());
});

test("an exact channel match opens the existing set without commissioning more work", async t => {
  const { page, review, reads } = await desk(t, "?run=" + other + "&set=new", 320, { model_provider: "api" });
  review.provider = "codex";
  review.status = review.pieces[0].status = "approved";
  await refreshDesk(page);
  await page.check('#channels input[value="x"]');
  assert.equal(await page.innerText("#create"), "Open draft set");
  assert.match(await page.innerText("#cost"), /no new model calls/);
  await page.check('#channels input[value="instagram"]');
  assert.match(await page.innerText("#cost"), /4 planned model calls use OpenAI API credits/);
  await page.uncheck('#channels input[value="instagram"]');
  await page.click("#create");
  await page.locator(".preview").waitFor();
  assert.equal(await page.inputValue("#campaign"), pending);
  assert.deepEqual(reads.at(-1), { run: other, set: pending });
});

function channelFixture() {
  const xOnly = campaign(pending, other, "review");
  const mixed = campaign(archived, run, "approved");
  mixed.channels.push("reddit");
  mixed.pieces.push({ ...mixed.pieces[0], channel: "reddit", title: "Sample", text: "Reddit only" });
  const config = {
    campaigns: [xOnly, mixed], model_provider: "api",
    channels: [{ id: "x", label: "X", max_chars: 220 },
      { id: "reddit", label: "Reddit", max_chars: 3600, profile: "Field notes" }],
  };
  return { xOnly, mixed, config };
}

test("a channel link survives holds and reloads without falling back to the first channel", async t => {
  const { config, mixed } = channelFixture();
  const { page } = await desk(t, "?channel=reddit", 320, config);
  assert.equal(await page.inputValue("#run"), run);
  assert.equal(await page.inputValue("#campaign"), archived);
  assert.equal(await page.innerText(".preview"), "Reddit only");
  const held = { ...mixed, channels: [], pieces: [], status: "blocked" };
  config.campaigns[1] = held;
  await refreshDesk(page);
  assert.ok(await page.isVisible("#hold"));
  assert.equal(await page.locator(".preview").count(), 0);
  assert.equal(new URL(page.url()).searchParams.get("channel"), "reddit");
  await page.reload();
  await page.locator("#hold").waitFor();
  config.campaigns[1] = mixed;
  await refreshDesk(page);
  assert.equal(await page.innerText(".preview"), "Reddit only");
  assert.equal(new URL(page.url()).searchParams.get("channel"), "reddit");
  await page.goto(origin + "/outreach/?run=" + other + "&set=" + pending + "&channel=reddit");
  await page.locator("#missing").waitFor();
  assert.match(await page.innerText("#missing"), /Reddit draft unavailable/);
  assert.ok(await page.isHidden("#workspace"));
  assert.equal(await page.getByRole("button", { name: "Approve draft" }).count(), 0);
  assert.equal(await page.locator(".preview").count(), 0);
  await page.click("#new");
  assert.ok(await page.isChecked('#channels input[value="reddit"]'));
  assert.ok(!await page.isChecked('#channels input[value="x"]'));
});

test("a channel handoff without a matching set preselects its voice and keeps choices on refresh", async t => {
  const { config } = channelFixture();
  const { page } = await desk(t, "?run=" + other + "&channel=reddit", 320, config);
  const selected = () => page.locator("#channels input:checked").evaluateAll(nodes => nodes.map(n => n.value));
  assert.deepEqual(await selected(), ["reddit"]);
  assert.equal(await page.inputValue("#campaign"), "new");
  assert.equal(await page.getByRole("link", { name: "Channel voices" }).getAttribute("href"), "/profiles/");
  assert.match(await page.innerText("#channels"), /Field notes/);
  await page.check('#channels input[value="x"]');
  await page.focus('#channels input[value="reddit"]');
  config.channels[1].profile = "<b>New voice</b>";
  await refreshDesk(page);
  assert.match(await page.innerText("#channels"), /<b>New voice<\/b>/);
  assert.equal(await page.locator("#channels b").count(), 0);
  assert.equal(await page.evaluate(() => document.activeElement.value), "reddit");
  assert.deepEqual(await selected(), ["x", "reddit"]);
  await page.reload();
  await page.locator("#compose").waitFor();
  assert.deepEqual(await selected(), ["x", "reddit"]);
  assert.equal(new URL(page.url()).searchParams.get("channel"), "reddit");
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  config.campaigns = config.campaigns.filter(item => item.run_id === run);
  await page.selectOption("#run", run);
  await page.locator(".preview").waitFor();
  await page.selectOption("#run", other);
  await page.locator("#compose").waitFor();
  assert.deepEqual(await selected(), [], "switching runs does not inherit the old paid order");
  assert.ok(await page.isDisabled("#create"));
});

test("a pressed free action cannot turn into a paid order during a keyboard or pointer gesture", async t => {
  const { config, xOnly } = channelFixture();
  const { page } = await desk(t, "?run=" + other + "&set=new&channel=x", 1280, config);
  const posts = [];
  await page.route(origin + "/api/outreach", route => {
    posts.push(route.request().postDataJSON());
    return route.fulfill({ status: 409, json: { error: "Captured fresh order" } });
  });
  for (const keyboard of [true, false]) {
    xOnly.status = "review";
    await refreshDesk(page);
    assert.equal(await page.innerText("#create"), "Open draft set");
    if (keyboard) {
      await page.focus("#create");
      await page.keyboard.down("Space");
    } else {
      await page.hover("#create");
      await page.mouse.down();
    }
    xOnly.status = "cancelled";
    await refreshDesk(page);
    assert.equal(await page.innerText("#create"), "Prepare draft");
    if (keyboard) await page.keyboard.up("Space");
    else await page.mouse.up();
    assert.deepEqual(posts, []);
  }
  await page.click("#create");
  await page.getByText("Captured fresh order").waitFor();
  assert.deepEqual(posts, [{ run_id: other, channels: ["x"] }]);
});

function authorFixture() {
  const current = { id: "1".repeat(32), name: "Mira North", series: "New notebook", version: 3, channels: ["x", "reddit"] };
  const second = { id: "2".repeat(32), name: "Sol Reed", series: "Field letters", version: 2, channels: ["x"] };
  const feed = campaign("3".repeat(32), other, "review");
  feed.bylines = { x: { name: "Market notes", series: "", version: 1, contributor_id: "" } };
  const named = campaign("4".repeat(32), other, "review");
  Object.assign(named, { contributor_id: current.id, contributor_version: 1,
    bylines: { x: { name: "Mira Lake", series: "Original notebook", version: 1, contributor_id: current.id } } });
  const { config } = channelFixture();
  Object.assign(config, { campaigns: [feed, named], contributors: [current, second] });
  return { config, current, second, feed, named };
}

function editionFixture() {
  const { config, second: author, feed } = authorFixture();
  const packet = key => ({
    id: key.repeat(32), run_id: other, approved_at: 1694000000, publish_after: 1694100000,
    work: { title: "Mining questions " + key, body: "Prepared text " + key, kind: "storyboard", version: 2,
      sources: [{ title: "Public guide", url: "https://syscoin.org/guide" }],
      story: { frames: [{ scene: "Header " + key, caption: "Each chain checks a different target." }] } },
  });
  const first = packet("6"), second = packet("7");
  const previous = { ...campaign("8".repeat(32), other), edition_id: first.id, edition: first };
  config.campaigns.unshift(previous);
  config.editions = [first, second];
  config.upcoming = config.editions.map(e => ({ id: e.id, run_id: e.run_id, title: e.work.title,
    work_version: e.work.version, publish_after: e.publish_after }));
  return { config, author, feed, first, second, previous };
}

for (const width of [320, 1280]) test("editions of one source reopen only matching work and keep approval separate at " + width, async t => {
  const { config, first, second, previous, feed, author } = editionFixture();
  const search = "?run=" + other + "&set=new&edition=" + second.id;
  const { page, reads } = await desk(t, search, width, config);
  const posts = [], created = { ...campaign("9".repeat(32), other, "review"), edition_id: second.id, edition: second };
  if (width === 1280) Object.assign(created, { contributor_id: author.id, contributor_version: author.version });
  await page.route(origin + "/api/outreach", route => {
    posts.push(route.request().postDataJSON());
    config.campaigns.unshift(created);
    return route.fulfill({ json: { id: created.id } });
  });
  assert.deepEqual(reads, [{ run: other }]);
  assert.equal(await page.inputValue("#edition"), second.id);
  assert.equal(await page.getAttribute("footer .dashboard", "href"), "/?run=" + other);
  assert.match(await page.innerText("#calendar-count"), /2 due/);
  await page.click("#calendar-count");
  assert.equal(await page.locator("#reminders a").last().getAttribute("href"), "/outreach/" + search);
  await page.click("#edition-name");
  const preview = await page.innerText("#edition-content");
  for (const value of [second.id, other, "Header 7", "Each chain checks", second.work.body, "https://syscoin.org/guide"])
    assert.ok(preview.includes(value));
  assert.ok(!preview.includes(first.work.body));
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await page.check('#channels input[value="x"]');
  assert.equal(await page.innerText("#create"), "Prepare draft");
  assert.match(await page.innerText("#cost"), /2 planned model calls/);
  await page.press('#channels input[value="x"]', "Enter");
  await page.evaluate(() => document.getElementById("compose").requestSubmit());
  assert.deepEqual(posts, []);
  await page.selectOption("#edition", first.id);
  assert.equal(await page.getAttribute("#create", "data-reopen"), previous.id);
  await page.selectOption("#edition", "");
  assert.equal(await page.getAttribute("#create", "data-reopen"), feed.id);
  await page.selectOption("#edition", second.id);
  if (width === 1280) await page.selectOption("#contributor", author.id);
  assert.deepEqual(posts, []);
  await page.click("#create");
  await page.getByRole("button", { name: "Approve draft" }).waitFor();
  assert.equal(await page.getByRole("button", { name: "Copy text" }).count(), 0);
  assert.deepEqual(posts, [{ run_id: other, channels: ["x"], edition_id: second.id,
    ...(width === 1280 ? { contributor_id: author.id, contributor_version: author.version } : {}) }]);
  assert.equal(new URL(page.url()).searchParams.get("edition"), second.id);
  assert.ok(reads.length >= 3);
  await page.reload();
  await page.locator("#workspace").waitFor();
  await page.click("#new");
  await page.check('#channels input[value="x"]');
  assert.equal(await page.innerText("#create"), "Open draft set");
  await page.click("#create");
  await page.locator("#workspace").waitFor();
  assert.equal(await page.inputValue("#campaign"), created.id);
  await page.selectOption("#campaign", previous.id);
  await page.getByRole("button", { name: "Copy text" }).waitFor();
  assert.equal(new URL(page.url()).searchParams.get("edition"), first.id);
  assert.equal(posts.length, 1);
});

test("edition links never substitute another source, matching author, channel or feed", async t => {
  const { config, first, second, previous } = editionFixture();
  const { page } = await desk(t, "?run=" + other + "&set=new&edition=" + second.id + "&channel=x", 320, config);
  config.editions.pop();
  config.upcoming.pop();
  await page.click("#create");
  await page.locator("#missing").waitFor();
  for (const query of ["?run=" + other + "&set=" + previous.id + "&edition=" + second.id,
    "?run=" + other + "&edition=" + first.id + "&edition=" + first.id,
    "?run=" + other + "&edition=", "?run=" + run + "&edition=" + first.id, "?edition=" + first.id]) {
    await page.goto(origin + "/outreach/" + query);
    await page.locator("#missing").waitFor();
    assert.match(await page.innerText("#missing"), /Edition unavailable/);
    assert.ok(await page.isHidden("#workspace"));
    assert.ok(await page.isHidden("#compose"));
    assert.ok(await page.isDisabled("#create"));
    assert.equal(await page.textContent("#edition-content"), "");
  }
});

test("edition withdrawals stop export and detach drafts until their original edition returns", async t => {
  const { config, first, second, previous } = editionFixture();
  const { page } = await desk(t, "?set=" + previous.id, 390, config);
  assert.equal(new URL(page.url()).searchParams.get("edition"), first.id);
  const blocked = { ...previous, status: "blocked", edition: null, pieces: [], channels: [] };
  config.campaigns[0] = blocked;
  config.editions.shift();
  config.upcoming.shift();
  await page.getByRole("button", { name: "Copy text" }).click();
  await page.locator("#hold").waitFor();
  assert.equal(await page.evaluate(() => window.copied), undefined);
  assert.equal(await page.textContent("#edition-content"), "");
  assert.ok(!(await page.textContent("body")).includes(first.work.body));
  config.campaigns[0] = previous;
  config.editions.unshift(first);
  await refreshDesk(page);
  await page.getByRole("button", { name: "Edit draft" }).click();
  await page.fill("textarea[name=body]", "Keep this edit for the first edition.");
  config.campaigns[0] = { ...previous, edition_id: second.id, edition: second };
  await refreshDesk(page);
  await page.locator("#paused-edit").waitFor();
  assert.equal(await page.locator("textarea[name=body]").count(), 0);
  config.campaigns[0] = previous;
  await refreshDesk(page);
  assert.equal(await page.inputValue("textarea[name=body]"), "Keep this edit for the first edition.");
  assert.ok(await page.isEnabled("#save"));
});

test("the same run and channels reopen only the chosen author's set with its saved byline", async t => {
  const { config, current, feed, named } = authorFixture();
  const { page } = await desk(t, "?run=" + other + "&set=new&channel=x", 320, config);
  assert.equal(await page.inputValue("#contributor"), "");
  assert.equal(await page.getAttribute("#contributor-link", "href"), "/profiles/?contributor=new");
  assert.equal(await page.getAttribute("#create", "data-reopen"), feed.id);
  assert.match(await page.innerText("#selection"), /Market notes/);
  await page.selectOption("#contributor", current.id);
  assert.equal(await page.getAttribute("#create", "data-reopen"), named.id);
  assert.equal(await page.innerText("#create"), "Open draft set");
  assert.match(await page.innerText("#selection"), /Mira Lake.*Original notebook/);
  await page.click("#create");
  const byline = page.locator("#detail .actions .byline");
  assert.match(await byline.innerText(), /Mira Lake.*Original notebook/);
  assert.match(await page.locator("#campaign option:checked").textContent(), /Mira Lake.*Original notebook/);
  assert.match(await page.locator('#campaign option[value="' + feed.id + '"]').textContent(), /Market notes/);
  assert.ok(await page.getByRole("button", { name: "Approve draft" }).isEnabled());
  await page.getByRole("button", { name: "Edit draft" }).click();
  await page.fill("textarea[name=body]", "Edited copy with the original author.");
  current.name = "Changed again";
  current.version++;
  await refreshDesk(page);
  assert.match(await byline.innerText(), /Mira Lake.*Original notebook/);
  assert.equal(await page.inputValue("textarea[name=body]"), "Edited copy with the original author.");
  assert.ok(await page.isEnabled("#save"));
  await page.getByRole("button", { name: "Discard edits" }).click();
  await page.selectOption("#campaign", feed.id);
  assert.match(await byline.innerText(), /Channel voice.*Market notes/);
  delete feed.bylines;
  await refreshDesk(page);
  assert.match(await byline.innerText(), /No saved byline/);
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
});

test("a contributor link restricts channels and only named requests include an exact author version", async t => {
  const { config, second } = authorFixture();
  const { page } = await desk(t, "?contributor=" + second.id, 320, config);
  const posts = [];
  await page.route(origin + "/api/outreach", route => {
    const payload = route.request().postDataJSON();
    posts.push(payload);
    if (!payload.contributor_id) return route.fulfill({ status: 409, json: { error: "Received feed request" } });
    const created = campaign("5".repeat(32), other, "review");
    Object.assign(created, { contributor_id: second.id, contributor_version: second.version,
      bylines: { x: { contributor_id: second.id, name: second.name, series: second.series, version: second.version } } });
    config.campaigns.push(created);
    return route.fulfill({ json: { id: created.id } });
  });
  assert.equal(await page.inputValue("#contributor"), second.id);
  assert.equal(await page.getAttribute("#contributor-link", "href"), "/profiles/?contributor=" + second.id);
  assert.ok(await page.isDisabled('#channels input[value="reddit"]'));
  await page.check('#channels input[value="x"]');
  await page.reload();
  await page.locator("#compose").waitFor();
  assert.equal(await page.inputValue("#contributor"), second.id);
  assert.ok(await page.isChecked('#channels input[value="x"]'));
  assert.match(await page.innerText("#cost"), /2 planned model calls/);
  assert.match(await page.innerText("#selection"), /Sol Reed/);
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await page.click("#create");
  await page.locator("#detail .byline").waitFor();
  assert.deepEqual(posts, [{ run_id: other, channels: ["x"], contributor_id: second.id, contributor_version: 2 }]);
  assert.match(await page.innerText("#detail .byline"), /Sol Reed.*Field letters/);
  await page.click("#new");
  assert.equal(await page.inputValue("#contributor"), second.id);
  await page.selectOption("#contributor", "");
  await page.check('#channels input[value="reddit"]');
  await page.click("#create");
  await page.getByText("Received feed request").waitFor();
  assert.deepEqual(posts[1], { run_id: other, channels: ["reddit"] });
});

test("a missing or changed author never becomes a new order for a different voice", async t => {
  const { config, second, feed } = authorFixture();
  const { page } = await desk(t, "?run=" + other + "&contributor=" + second.id + "&channel=x", 390, config);
  assert.ok(await page.isEnabled("#create"));
  second.version++;
  second.series = "New edition";
  // The author changed after the last poll. Save must refresh without placing the old order.
  await page.click("#create");
  await page.locator("#accept-author").waitFor();
  assert.ok(await page.isDisabled("#create"));
  assert.match(await page.innerText("#author-note"), /changed/);
  await page.click("#accept-author");
  assert.ok(await page.isEnabled("#create"));
  config.contributors.pop();
  await refreshDesk(page);
  assert.ok(await page.isDisabled("#create"));
  assert.equal(await page.inputValue("#contributor"), second.id);
  assert.match(await page.innerText("#author-note"), /unavailable/);
  await page.locator("#compose").evaluate(form => form.requestSubmit());
  await page.goto(origin + "/outreach/?run=" + other + "&contributor=invalid&channel=x");
  await page.locator("#compose").waitFor();
  assert.ok(await page.isDisabled("#create"));
  assert.match(await page.innerText("#author-note"), /unavailable/);
  await page.goto(origin + "/outreach/?run=" + other + "&set=" + feed.id + "&contributor=" + second.id);
  await page.locator("#missing").waitFor();
  assert.ok(await page.isHidden("#workspace"));
  assert.equal(await page.locator(".preview").count(), 0);
});

test("switching authors while pressing Open cannot authorize a new paid draft", async t => {
  const { config, second } = authorFixture();
  const { page } = await desk(t, "?run=" + other + "&set=new&channel=x", 1280, config);
  assert.equal(await page.innerText("#create"), "Open draft set");
  await page.focus("#create");
  await page.keyboard.down("Space");
  await page.locator("#contributor").evaluate((select, id) => {
    select.value = id;
    select.dispatchEvent(new Event("change"));
  }, second.id);
  assert.equal(await page.innerText("#create"), "Prepare draft");
  await page.keyboard.up("Space");
  await page.locator("#message.warning").waitFor();
  assert.match(await page.innerText("#message"), /changed/);
});
