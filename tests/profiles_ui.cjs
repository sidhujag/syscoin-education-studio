// node --test tests/profiles_ui.cjs with playwright-core on NODE_PATH. No Studio server is needed.
const { test, before, after } = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const { chromium } = require("playwright-core");
const origin = "http://localhost:39811", attribution = "Syscoin Studio";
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

async function fixture(t, channel = "reddit", width = 1280, offline = false, extra = {}) {
  const page = await browser.newPage({ viewport: { width, height: 850 }, isMobile: width < 600, hasTouch: width < 600 });
  const errors = [], data = { profiles: profiles(), attribution };
  if (extra.contributors) data.contributors = extra.contributors;
  if (extra.starters) data.starters = extra.starters;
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
    if (url.href === origin + "/api/contributors" && req.method() === "POST") {
      const change = req.postDataJSON();
      app.posts.push(change);
      if (app.beforeCommitDrop) return route.abort("connectionreset");
      if (app.reject) return route.fulfill({ status: 400, json: { error: app.reject } });
      const rows = data.contributors ||= [];
      const current = rows.find(row => row.id === change.id);
      if ((current?.version || 0) !== change.version) return route.fulfill({ status: 409, json: { error: "Changed" } });
      const intro = change.intro ?? current?.intro ?? "";
      const ticker = change.ticker ?? current?.ticker ?? false;
      const contributor = Object.assign(current || { approved: 0, lessons: [] }, change, {
        version: change.version + 1, updated_at: 1786420000,
        bio: change.name + " · " + data.attribution + ". " +
          (intro || "For " + change.audience.replace(/\.$/, "") + ".") + (ticker ? " · $SYS" : ""),
      });
      if (!current) rows.push(contributor);
      if (app.lostResponse) return route.abort("connectionreset");
      return route.fulfill({ json: { contributor } });
    }
    if (url.origin === origin && !url.search && url.pathname === "/api/profiles") {
      if (app.offline) return route.fulfill({ status: 503, json: { error: "Offline" } });
      if (req.method() === "GET") return route.fulfill({ json: data });
      if (req.method() === "POST") {
        const change = req.postDataJSON();
        app.posts.push(change);
        if (app.reject) return route.fulfill({ status: 400, json: { error: app.reject } });
        const profile = data.profiles.find(p => p.channel === change.channel);
        if (profile.version !== change.version) return route.fulfill({ status: 409, json: { error: "Changed" } });
        const credit = change.name === data.attribution ? data.attribution : change.name + " · " + data.attribution;
        Object.assign(profile, change, { version: change.version + 1, updated_at: 1786420000,
          bio: credit + ". For " + change.audience.replace(/\.$/, "") + "." });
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
  await page.goto(origin + "/profiles/" + (extra.query || (channel ? "?channel=" + channel : "")));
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

const byline = {
  name: "Lumen", audience: "readers comparing validation rules", voice: "Use a concrete example and a short question.",
  channels: ["x", "reddit"], series: "One question at a time", learn: false,
};
function savedByline() {
  return { ...byline, id: "a".repeat(32), version: 1, updated_at: 1786420000, learn: true,
    bio: byline.name + " · " + attribution + ". For " + byline.audience + ".", approved: 2, lessons: ["Open with a question."] };
}
function authors(t, target = "new", width = 1280) {
  return fixture(t, "", width, false, { contributors: [savedByline()], starters: [byline], query: "?contributor=" + target });
}
async function fillContributor(page) {
  for (const key of ["name", "audience", "voice", "series"]) await page.fill("#" + key, byline[key]);
}

test("a long audience wraps in full on a phone and pasted line breaks become single spaces", async t => {
  const { page, posts } = await fixture(t, "reddit", 390);
  const audience = "readers learning how shared mining work differs from the validity checks made by each network";
  const area = page.locator("#audience");
  await area.fill(audience.replace(" differs ", "  \n differs  \n "));
  assert.equal(await area.inputValue(), audience);
  assert.ok(await area.evaluate(el => el.scrollHeight <= el.clientHeight + 1 && el.scrollWidth <= el.clientWidth + 1));
  await page.click("#save");
  await page.locator("#copy").waitFor();
  assert.equal(posts[0].audience, audience);
});

for (const width of [1280, 390]) test("a new contributor uses an explicit channel selection and a disclosed byline at " + width, async t => {
  const { page, posts } = await fixture(t, "x", width, false, { contributors: [] });
  await page.click("#add-contributor");
  assert.equal(new URL(page.url()).searchParams.get("contributor"), "new");
  assert.ok(await page.isHidden("#starter"));
  assert.ok(!await page.isChecked("#learn"));
  assert.ok(!await page.isChecked("#ticker"));
  assert.ok(await page.isHidden("#prepare"));
  assert.ok(await page.isHidden("#write-column"));
  await fillContributor(page);
  await page.click("#save");
  assert.equal(posts.length, 0);
  for (const id of byline.channels) await page.check('#channel-options input[value="' + id + '"]');
  await page.fill("#series", "A".repeat(56));
  await page.click("#save");
  assert.equal(posts.length, 0);
  await page.fill("#series", byline.series);
  await page.click("#save");
  await page.locator("#prepare").waitFor();
  const id = posts[0].id;
  assert.match(id, /^[a-f0-9]{32}$/);
  assert.deepEqual(posts, [{ ...byline, id, version: 0 }]);
  assert.equal(new URL(page.url()).searchParams.get("contributor"), id);
  assert.equal(await page.getAttribute("#prepare", "href"), "/outreach/?contributor=" + id);
  assert.equal(await page.getAttribute("#write-column", "href"), "/columns/?contributor=" + id);
  assert.equal(await page.textContent("#bio"), savedByline().bio);
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await page.reload();
  await page.locator("#prepare").waitFor();
  assert.equal(await page.inputValue("#series"), byline.series);
  assert.equal(await page.locator("#channel-options input:checked").count(), 2);
});

test("an example is a draft and replacing typed work requires an explicit choice", async t => {
  const { page, posts } = await authors(t, "new", 390);
  await page.fill("#name", "My own byline");
  page.once("dialog", dialog => dialog.dismiss());
  await page.selectOption("#starter", byline.name);
  assert.equal(await page.inputValue("#name"), "My own byline");
  page.once("dialog", dialog => dialog.accept());
  await page.selectOption("#starter", byline.name);
  assert.equal(await page.inputValue("#voice"), byline.voice);
  assert.ok(await page.isHidden("#prepare"));
  assert.ok(!await page.isChecked("#learn"));
  await page.selectOption("#channel", "reddit");
  assert.ok(await page.isHidden("#starter"));
  await page.click("#add-contributor");
  assert.equal(await page.inputValue("#series"), byline.series);
  assert.equal(posts.length, 0);
});

test("the optional byline intro wraps, copies the disclosure and can be explicitly cleared", async t => {
  const starter = { ...byline, intro: "I explain how to read block explorer data." };
  const { page, posts } = await fixture(t, "x", 390, false, { starters: [starter] });
  assert.ok(await page.isHidden("#intro"));
  await page.click("#add-contributor");
  await page.selectOption("#starter", byline.name);
  assert.equal(await page.inputValue("#intro"), starter.intro);
  assert.equal(await page.textContent("#bio"), byline.name + " · " + attribution + ". " + starter.intro);
  const intro = "I explain how to compare what three explorers can tell us about the very same transaction.";
  assert.equal(intro.length, 90);
  await page.fill("#intro", intro + "!");
  await page.click("#save");
  assert.equal(posts.length, 0);
  await page.fill("#intro", intro.replace(" three ", "  \n three\n "));
  assert.equal(await page.inputValue("#intro"), intro);
  assert.ok(await page.locator("#intro").evaluate(el => el.scrollHeight <= el.clientHeight + 1 && el.scrollWidth <= el.clientWidth + 1));
  assert.ok(await page.isHidden("#copy"));
  const bio = byline.name + " · " + attribution + ". " + intro;
  assert.equal(await page.textContent("#bio"), bio);
  await page.click("#save");
  await page.click("#copy");
  assert.equal(posts[0].intro, intro);
  assert.equal(await page.evaluate(() => window.copied), bio);
  await page.fill("#intro", "");
  assert.equal(await page.textContent("#bio"), savedByline().bio);
  await page.click("#save");
  await page.locator("#copy").waitFor();
  assert.equal(posts[1].intro, "");
  assert.equal(await page.textContent("#bio"), savedByline().bio);
});

test("a full pen name uses the supplied project credit and an optional bio-only ticker", async t => {
  const starter = { ...byline, name: "Jules Vega", intro: "I bring the strongest objection I can find." };
  const { page, posts, data } = await fixture(t, "x", 390, false, { starters: [starter] });
  assert.ok(await page.isHidden("#ticker"));
  assert.ok(await page.isHidden("#write-column"));
  data.attribution = "Syscoin Studio Editorial";
  await page.click("#reload");
  await page.click("#add-contributor");
  await page.selectOption("#starter", starter.name);
  const credit = starter.name + " · " + data.attribution + ". " + starter.intro;
  assert.equal(await page.textContent("#credit"), data.attribution);
  assert.equal(await page.inputValue("#name"), starter.name);
  assert.equal(await page.textContent("#bio"), credit);
  const checkbox = page.getByRole("checkbox", { name: "Include $SYS in the bio" });
  assert.ok(!await checkbox.isChecked());
  await checkbox.check();
  assert.equal(await page.textContent("#bio"), credit + " · $SYS");
  await page.click("#save");
  await page.click("#copy");
  assert.deepEqual(posts[0], { ...starter, ticker: true, version: 0, id: posts[0].id });
  assert.equal(await page.evaluate(() => window.copied), credit + " · $SYS");
  assert.equal(await page.getAttribute("#write-column", "href"), "/columns/?contributor=" + posts[0].id);
  await page.reload();
  await page.locator("#draft-status").waitFor();
  assert.ok(await checkbox.isChecked());
  await page.click("#jump-bio");
  assert.ok(await page.locator("#write-column").evaluate(el => el.getBoundingClientRect().bottom <= innerHeight));
  await checkbox.uncheck();
  assert.equal(await page.getAttribute("#write-column", "href"), null);
  assert.equal(await page.textContent("#bio"), credit);
  await page.click("#save");
  await page.locator("#write-column").waitFor();
  assert.equal(posts[1].ticker, false);
  assert.equal(await page.textContent("#bio"), credit);
  await page.selectOption("#channel", "x");
  assert.ok(await page.isHidden("#ticker"));
  assert.equal(await page.getAttribute("#write-column", "href"), null);
});

test("widening the editor reveals the selected contributor in a long list", async t => {
  const contributors = Array.from({ length: 18 }, (_, i) => ({ ...savedByline(),
    id: (i + 1).toString(16).padStart(32, "0"), name: "Contributor " + (i + 1) }));
  const { page } = await fixture(t, "x", 800, false, { contributors });
  const id = contributors.at(-1).id;
  await page.selectOption("#channel", id);
  await page.fill("#intro", "An unsaved note.");
  await page.setViewportSize({ width: 1280, height: 840 });
  await page.locator("#contributors").waitFor();
  await page.waitForFunction(() => {
    const list = document.querySelector("#contributors").getBoundingClientRect();
    const chosen = document.querySelector('#contributors [aria-pressed="true"]').getBoundingClientRect();
    return chosen.top >= list.top && chosen.bottom <= list.bottom;
  });
  assert.equal(await page.inputValue("#channel"), id);
  assert.equal(await page.inputValue("#intro"), "An unsaved note.");
});

test("a channel conflict keeps disjoint choices from both editors and preserves the contributor ID", async t => {
  const { page, data, posts } = await authors(t, savedByline().id);
  assert.ok(await page.isHidden("#starter"));
  await page.fill("#name", "New byline");
  assert.ok(await page.isVisible("#lessons"));
  await page.uncheck('#channel-options input[value="reddit"]');
  await page.check('#channel-options input[value="telegram"]');
  assert.ok(await page.isHidden("#lessons"));
  assert.ok(await page.isHidden("#prepare"));
  const intro = "I explain how to compare confirmation counts.";
  Object.assign(data.contributors[0], { version: 2, channels: ["x", "reddit", "discord"], series: "Revised series", intro, ticker: true });
  await page.click("#save");
  await page.locator("#comparison").waitFor();
  await page.click("#keep");
  assert.equal(await page.inputValue("#series"), "Revised series");
  assert.equal(await page.inputValue("#intro"), intro);
  assert.ok(await page.isChecked("#ticker"));
  assert.equal(posts.length, 1);
  await page.click("#save");
  await page.locator("#prepare").waitFor();
  assert.deepEqual(posts[1].channels, ["x", "telegram", "discord"]);
  assert.equal(posts[1].name, "New byline");
  assert.equal(posts[1].version, 2);
  assert.equal(posts[1].intro, intro);
  assert.equal(posts[1].ticker, true);
  assert.equal(posts[1].id, savedByline().id);
});

for (const target of ["new", "existing", "feed"]) test("duplicate names can be corrected in place · " + target + " profile", async t => {
  const { page, posts } = await authors(t, target === "new" ? "new" : savedByline().id);
  if (target === "feed") await page.click('.channel-choice[data-channel="x"]');
  if (target === "new") await page.selectOption("#starter", byline.name);
  else await page.fill("#name", "Duplicate name");
  const message = "That name is already in use. Choose a distinct editorial name.";
  let first;
  await page.route(origin + (target === "feed" ? "/api/profiles" : "/api/contributors"), route => {
    first = route.request().postDataJSON();
    return route.fulfill({ status: 409, json: { error: message } });
  }, { times: 1 });
  await page.click("#save");
  await page.locator("#problem").waitFor();
  assert.equal(await page.textContent("#problem"), message);
  assert.ok(await page.isHidden("#conflict"));
  await page.fill("#name", "Original name");
  await page.click("#save");
  await page.locator("#copy").waitFor();
  assert.deepEqual(posts, [{ ...first, name: "Original name" }]);
});

test("an uncertain create retains the same ID through retry and reconciles a dropped receipt", async t => {
  const app = await authors(t), { page, posts } = app;
  await page.selectOption("#starter", byline.name);
  app.beforeCommitDrop = true;
  await page.click("#save");
  await page.locator("#problem").waitFor();
  assert.ok(await page.isDisabled("#starter"));
  await page.click("#reload");
  await page.locator("#save:enabled").waitFor();
  app.beforeCommitDrop = false;
  app.lostResponse = true;
  await page.click("#save");
  await page.getByText(/couldn’t confirm/).waitFor();
  assert.equal(posts[0].id, posts[1].id);
  await page.click("#reload");
  await page.locator("#prepare").waitFor();
  assert.equal(posts.length, 2);
  assert.equal(await page.getAttribute("#prepare", "href"), "/outreach/?contributor=" + posts[0].id);
});

test("accepting a recovered create after more edits opens the saved contributor", async t => {
  const app = await authors(t), { page, posts } = app;
  await page.selectOption("#starter", byline.name);
  await page.fill("#name", "Original byline");
  app.lostResponse = true;
  await page.click("#save");
  await page.locator("#problem").waitFor();
  await page.fill("#name", "Another edit");
  await page.click("#reload");
  await page.locator("#comparison").waitFor();
  page.once("dialog", dialog => dialog.accept());
  await page.click("#accept");
  await page.locator("#prepare").waitFor();
  assert.equal(await page.inputValue("#name"), "Original byline");
  assert.equal(await page.getAttribute("#prepare", "href"), "/outreach/?contributor=" + posts[0].id);
  assert.equal(posts.length, 1);
});

test("a mismatched contributor receipt cannot clear unsaved work or offer an outreach link", async t => {
  const { page } = await authors(t, savedByline().id);
  await page.route(origin + "/api/contributors", route => route.fulfill({ json: {
    contributor: { ...savedByline(), version: 2, channels: ["x"], name: "Local name" },
  } }));
  await page.fill("#name", "Local name");
  await page.click("#save");
  await page.locator("#problem").waitFor();
  assert.equal(await page.inputValue("#name"), "Local name");
  assert.ok(await page.isHidden("#prepare"));
  assert.ok(await page.isHidden("#copy"));
});

test("a missing contributor cannot silently select a project feed", async t => {
  const { page } = await authors(t, "x");
  assert.ok(await page.isVisible("#unknown"));
  assert.ok(await page.isHidden("#editor"));
});

test("the project credit appears once and its normalized name is reserved for project feeds", async t => {
  const { page, posts } = await authors(t, savedByline().id);
  await page.fill("#name", "Ｓｙｓｃｏｉｎ   STUDIO");
  assert.equal(await page.textContent("#bio"), attribution + ". For " + byline.audience + ".");
  await page.click("#save");
  assert.match(await page.locator("#name").evaluate(el => el.validationMessage), /reserved for the project/);
  assert.deepEqual(posts, []);
  await page.click('.channel-choice[data-channel="x"]');
  await page.fill("#name", attribution);
  const bio = attribution + ". For readers comparing how blockchains work.";
  assert.equal(await page.textContent("#bio"), bio);
  await page.click("#save");
  await page.click("#copy");
  assert.equal(await page.evaluate(() => window.copied), bio);
  assert.equal(posts.length, 1);
});
