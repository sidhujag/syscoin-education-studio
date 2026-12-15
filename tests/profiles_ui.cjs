// node --test tests/profiles_ui.cjs with playwright-core on NODE_PATH. No Studio server is needed.
const { test, before, after } = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const { chromium } = require("playwright-core");
const origin = "http://localhost:39811", attribution = "Syscoin education · AI-assisted";
let browser;
before(async () => { browser = await chromium.launch({ headless: true, executablePath: process.env.CHROME_PATH }); });
after(async () => browser?.close());

function profiles() {
  return [
    ["x", "X", "Field notes"], ["instagram", "Instagram", "Visual guide"], ["telegram", "Telegram", "Weekly briefing"],
    ["discord", "Discord", "The workshop"], ["reddit", "Reddit", "Open questions"], ["developer", "Developer review", "Under the hood"],
    ["media", "Media briefing", "The fact sheet"], ["partnership", "Partnership conversation", "Shared lessons"],
  ].map(([channel, label, name]) => ({
    channel, label, name, audience: "readers comparing how blockchains work",
    voice: "Start with a fair objection. Walk through one concrete example, explain what the evidence supports and invite corrections.",
    learn: true, version: 0, updated_at: null, approved: channel === "reddit" ? 3 : 0,
    lessons: channel === "reddit" ? ["Start with a reader’s question.", "Keep paragraphs short and use a worked example."] : [],
    bio: name + " · " + attribution + ". For readers comparing how blockchains work.",
  }));
}

async function fixture(t, channel = "reddit", width = 1280, offline = false) {
  const page = await browser.newPage({ viewport: { width, height: 850 }, isMobile: width < 600, hasTouch: width < 600 });
  const errors = [], data = { profiles: profiles(), attribution };
  const app = { page, data, offline, posts: [], reject: "", lostResponse: false };
  page.on("pageerror", error => errors.push(error.message));
  page.setDefaultTimeout(6000);
  t.after(async () => { await page.close(); assert.deepEqual(errors, []); });
  await page.addInitScript(() => Object.defineProperty(navigator, "clipboard", {
    value: { writeText: async text => { window.copied = text; } },
  }));
  const files = { "/profiles/": "profiles.html", "/profiles.js": "profiles.js", "/profiles.css": "profiles.css",
    "/outreach.css": "outreach.css", "/syscoin-mark.svg": "syscoin-mark.svg" };
  await page.context().route("**/*", route => {
    const req = route.request(), url = new URL(req.url());
    if (url.origin === origin && !url.search && url.pathname === "/api/profiles") {
      if (app.offline) return route.fulfill({ status: 503, json: { error: "Offline" } });
      if (req.method() === "GET") return route.fulfill({ json: data });
      if (req.method() === "POST") {
        const change = req.postDataJSON();
        app.posts.push(change);
        if (app.reject) return route.fulfill({ status: 400, json: { error: app.reject } });
        const profile = data.profiles.find(p => p.channel === change.channel);
        if (profile.version !== change.version) return route.fulfill({ status: 409, json: { error: "Changed" } });
        Object.assign(profile, change, { version: change.version + 1, updated_at: 1786420000,
          bio: change.name + " · " + attribution + ". For " + change.audience.replace(/\.$/, "") + "." });
        if (app.lostResponse) return route.abort("connectionreset");
        return route.fulfill({ json: { profile } });
      }
    }
    if (url.origin === origin && files[url.pathname] && req.method() === "GET") {
      return route.fulfill({ path: path.join(__dirname, "../web", files[url.pathname]) });
    }
    errors.push(req.method() + " " + url.href);
    return route.abort();
  });
  await page.goto(origin + "/profiles/" + (channel ? "?channel=" + channel : ""));
  await page.locator("#loading").waitFor({ state: "hidden" });
  return app;
}

test("deep links and the bio use the exact saved channel, with mobile and desktop navigation", async t => {
  const { page, data, posts } = await fixture(t);
  assert.equal(await page.textContent("#heading"), "Reddit");
  assert.equal(await page.locator("#lessons li").count(), 2);
  assert.equal(await page.getAttribute(".brand", "href"), "/");
  assert.equal(await page.getAttribute("nav a", "href"), "/outreach/");
  await page.click("#copy");
  await page.waitForFunction(() => window.copied);
  assert.equal(await page.evaluate(() => window.copied), data.profiles[4].bio);
  await page.fill("#name", "Technical questions");
  await page.fill("#audience", "curious readers.");
  await page.uncheck("#learn");
  assert.ok(await page.isHidden("#copy"));
  assert.ok(await page.isHidden("#lessons"));
  assert.equal(await page.textContent("#bio"), "Technical questions · " + attribution + ". For curious readers.");
  await page.click("#save");
  await page.locator("#copy").waitFor();
  assert.deepEqual(posts, [{ channel: "reddit", version: 0, name: "Technical questions", audience: "curious readers.",
    voice: data.profiles[4].voice, learn: false }]);
  await page.locator('[data-channel="x"].channel-choice').click();
  assert.equal(new URL(page.url()).searchParams.get("channel"), "x");
  assert.equal(await page.inputValue("#name"), "Field notes");
  for (const width of [320, 390, 640, 720, 900, 1040, 1320]) {
    await page.setViewportSize({ width, height: 820 });
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), "overflow at " + width);
  }
});

test("unsaved channel changes survive switching, refresh and declined discard", async t => {
  const { page, posts } = await fixture(t, "", 360);
  await page.fill("#name", "My first edit");
  await page.selectOption("#channel", "discord");
  await page.fill("#voice", "Use two short examples.");
  assert.equal(await page.textContent("#unsaved"), "2 unsaved");
  await page.click("#reload");
  await page.click("#unsaved");
  assert.equal(await page.inputValue("#name"), "My first edit");
  page.once("dialog", dialog => dialog.dismiss());
  await page.click("#discard");
  assert.equal(await page.inputValue("#name"), "My first edit");
  assert.equal(await page.evaluate(() => window.dispatchEvent(new Event("beforeunload", { cancelable: true }))), false);
  await page.selectOption("#channel", "discord");
  assert.equal(await page.inputValue("#voice"), "Use two short examples.");
  assert.deepEqual(posts, []);
});

test("keeping edits after a conflict preserves a newer audience when only whitespace was changed", async t => {
  const { page, data, posts } = await fixture(t);
  await page.fill("#name", "Local name");
  await page.fill("#voice", "Explain the scope, then ask one precise question.");
  await page.fill("#audience", data.profiles[4].audience + "  ");
  Object.assign(data.profiles[4], { version: 1, name: "Server name", audience: "protocol developers" });
  await page.click("#save");
  await page.locator("#comparison").waitFor();
  assert.ok(await page.isDisabled("#save"));
  assert.equal(await page.inputValue("#name"), "Local name");
  assert.match(await page.textContent("#latest"), /Server name/);
  await page.click("#keep");
  assert.equal(await page.inputValue("#name"), "Local name");
  assert.equal(await page.inputValue("#audience"), "protocol developers");
  assert.equal(posts.length, 1);
  await page.click("#save");
  await page.locator("#copy").waitFor();
  assert.equal(posts[1].version, 1);
  assert.equal(posts[1].audience, "protocol developers");
  assert.equal(posts[1].voice, "Explain the scope, then ask one precise question.");
});

test("offline recovery and rejected edits keep the typed direction", async t => {
  const app = await fixture(t, "telegram", 390, true);
  const { page, posts } = app;
  assert.ok(await page.isVisible("#error"));
  app.offline = false;
  await page.click("#reload");
  await page.fill("#name", "@someone");
  await page.click("#save");
  assert.equal(posts.length, 0);
  await page.fill("#name", "Weekly questions");
  await page.fill("#voice", "Explain briefly with an example.");
  app.reject = "Use public language.";
  await page.click("#save");
  await page.locator("#problem").waitFor();
  assert.equal(await page.textContent("#problem"), app.reject);
  assert.equal(await page.inputValue("#voice"), "Explain briefly with an example.");
  assert.ok(await page.isHidden("#copy"));
});

test("a lost response reconciles the trimmed save without a second write", async t => {
  const app = await fixture(t);
  const voice = "Open with the question a new reader might ask.";
  await app.page.fill("#voice", voice + "  ");
  app.lostResponse = true;
  await app.page.click("#save");
  await app.page.locator("#problem").waitFor();
  assert.equal(await app.page.inputValue("#voice"), voice + "  ");
  await app.page.click("#reload");
  await app.page.locator("#copy").waitFor();
  assert.equal(await app.page.inputValue("#voice"), voice);
  assert.equal(app.posts.length, 1);
  assert.ok(await app.page.isHidden("#conflict"));
});

test("unavailable channels require an explicit choice before editing", async t => {
  const { page, posts } = await fixture(t, "missing", 360);
  assert.ok(await page.isVisible("#unknown"));
  assert.ok(await page.isHidden("#editor"));
  assert.equal(await page.inputValue("#channel"), "");
  await page.selectOption("#channel", "instagram");
  assert.equal(await page.inputValue("#name"), "Visual guide");
  assert.deepEqual(posts, []);
});

for (const fault of ["wrong channel", "stale version", "wrong fields"]) {
  test("a response with " + fault + " leaves the draft unsaved", async t => {
    const { page, data } = await fixture(t);
    await page.route(origin + "/api/profiles", route => {
      const submitted = route.request().postDataJSON();
      const profile = { ...data.profiles[4], ...submitted, version: submitted.version + 1 };
      if (fault === "wrong channel") profile.channel = "telegram";
      if (fault === "stale version") profile.version--;
      if (fault === "wrong fields") profile.learn = !submitted.learn;
      return route.fulfill({ json: { profile } });
    }, { times: 1 });
    await page.fill("#voice", "Use short and verifiable examples.");
    await page.click("#save");
    await page.locator("#problem").waitFor();
    assert.equal(await page.inputValue("#voice"), "Use short and verifiable examples.");
    assert.ok(await page.isHidden("#copy"));
    assert.equal(await page.textContent("#unsaved"), "1 unsaved");
  });
}

test("a temporarily missing channel keeps edits without sending them to another channel", async t => {
  const { page, data, posts } = await fixture(t, "x");
  await page.fill("#name", "Local field notes");
  const profile = data.profiles.shift();
  await page.click("#reload");
  await page.locator("#conflict-note").waitFor();
  assert.equal(await page.inputValue("#name"), "Local field notes");
  assert.ok(await page.isDisabled("#save"));
  data.profiles.unshift(profile);
  await page.click("#reload");
  await page.locator("#save:enabled").waitFor();
  assert.equal(await page.inputValue("#name"), "Local field notes");
  assert.equal(await page.inputValue("#channel"), "x");
  assert.deepEqual(posts, []);
});

test("outer whitespace alone cannot start a new profile version or reset style cues", async t => {
  const { page, data, posts } = await fixture(t);
  await page.fill("#voice", "  " + data.profiles[4].voice + "  ");
  assert.ok(await page.isDisabled("#save"));
  assert.ok(await page.isHidden("#unsaved"));
  assert.ok(await page.isVisible("#lessons"));
  assert.deepEqual(posts, []);
});

test("style cues belong to a channel and editorial name, independent of audience and voice", async t => {
  const { page, data } = await fixture(t);
  await page.fill("#voice", "Use one carefully worked example.");
  await page.fill("#audience", "developers");
  assert.ok(await page.isVisible("#lessons"));
  await page.fill("#name", "Another editorial name");
  assert.ok(await page.isHidden("#lessons"));
  assert.ok(await page.isHidden("#approved"));
  await page.fill("#name", data.profiles[4].name);
  assert.ok(await page.isVisible("#lessons"));
  await page.uncheck("#learn");
  assert.ok(await page.isHidden("#lessons"));
});
