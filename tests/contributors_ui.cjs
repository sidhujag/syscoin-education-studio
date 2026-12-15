// NODE_PATH=... node --test tests/contributors_ui.cjs. Every request is intercepted.
const { test, before, after } = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const { chromium } = require("playwright-core");
let browser;
before(async () => { browser = await chromium.launch({ headless: true, executablePath: process.env.CHROME_PATH }); });
after(async () => browser?.close());

const origin = "http://localhost:39841", shared = "/api/contributor-desk", owner = "/api/private/contributor-desk";
const aid = "a".repeat(32), bid = "b".repeat(32), attribution = "Syscoin Studio";
const names = { x: "X", instagram: "Instagram", telegram: "Telegram", discord: "Discord", reddit: "Reddit",
  developer: "Developer review", media: "Media briefing", partnership: "Partnership conversation" };
const byline = (id, name) => ({
  id, name, version: 2, audience: "curious readers", intro: "I follow the details in a block explorer.",
  series: "The weekly question", ticker: true, channels: Object.keys(names), voice: "Stay specific and show examples.",
  learn: false, approved: 0, lessons: [], bio: name + " · " + attribution + ". I follow the details in a block explorer. · $SYS",
});
const plan = channel => ({ channel, label: names[channel], handle: "", intro: "", voice: "", status: "planned", version: 0 });
const duplicate = "Another contributor marked this handle ready on this channel. Choose another handle or save as planned.";
async function fixture(t, { width = 1280, view = "channels", id = aid, locked = false, empty = false, profiles = false } = {}) {
  const page = await browser.newPage({ viewport: { width, height: 850 }, serviceWorkers: "block", isMobile: width < 600, hasTouch: width < 600 });
  const people = empty ? [] : [byline(aid, "Jules Vega"), byline(bid, "Mika Chen")];
  const app = { page, people, calls: [], writes: [], locked, expires: 0, plans: {}, notes: {}, errors: [] };
  for (const person of people) {
    app.plans[person.id] = person.channels.map(plan);
    app.notes[person.id] = [{ id: "3".repeat(32), body: "Local idea from " + person.name + " <em>example</em>",
      version: 1, status: "open", created_at: 1792000000 }];
  }
  page.setDefaultTimeout(4000);
  page.on("pageerror", err => app.errors.push(err.message));
  t.after(async () => { await page.close(); assert.deepEqual(app.errors, []); });
  await page.addInitScript(() => Object.defineProperty(navigator, "clipboard", {
    value: { writeText: async text => { window.copied = text; } },
  }));
  const files = new Set(["syscoin-mark.svg", "outreach.css", "contributors.js", "contributors.css",
    "contributors.html", "profiles.js", "profiles.css", "profiles.html"]);
  await page.context().route("**/*", async route => {
    const req = route.request(), url = new URL(req.url()), get = req.method() === "GET";
    const file = url.pathname === "/contributors/" ? "contributors.html" :
      url.pathname === "/profiles/" ? "profiles.html" : url.pathname.slice(1);
    if (url.origin === origin && get && files.has(file))
      return route.fulfill({ path: path.join(__dirname, "../web", file) });
    if (url.href === origin + "/api/profiles" && get) {
      const feed = { ...byline(aid, "Field notes"), id: undefined, channel: "x", label: "X" };
      return route.fulfill({ json: { profiles: [feed], contributors: people, attribution } });
    }
    const privateView = url.pathname === owner;
    if (url.origin !== origin || ![owner, shared].includes(url.pathname)) {
      app.errors.push(url.href);
      return route.abort();
    }
    const body = get ? null : req.postDataJSON();
    const who = get ? url.searchParams.get("contributor") : body.contributor_id;
    app.calls.push(url.pathname);
    const person = people.find(item => item.id === who);
    if (!person || (get && url.search !== "?contributor=" + who) || (body && (url.search ||
        req.headers()["content-type"] !== "application/json" || privateView !== (body.action !== "channel")))) {
      app.errors.push(req.method() + " " + url.href);
      return route.abort();
    }
    if (app.offline) return route.abort("connectionreset");
    if (privateView && app.locked) return route.fulfill({ status: 403, json: { error: "Unlock." } });
    const channels = app.plans[who], ideas = app.notes[who];
    const stale = () => route.fulfill({ status: 409, json: { error: "Changed elsewhere." } });
    if (body) {
      app.writes.push(body);
      if (app.beforeDrop) return route.abort("connectionreset");
      if (app.reject) return route.fulfill({ status: 400, json: { error: app.reject } });
      if (person.version !== body.contributor_version) return stale();
      if (body.action === "channel") {
        const card = channels.find(row => row.channel === body.channel);
        if (card.version !== body.version) return stale();
        if (body.status === "ready") {
          if (card.status === "ready" && (card.handle !== body.handle ||
              (card.intro || person.intro) !== (body.intro || person.intro))) return stale();
          if (body.handle && people.some(other => other.id !== who && app.plans[other.id].some(item =>
            item.channel === body.channel && item.status === "ready" && item.handle.toLowerCase() === body.handle.toLowerCase()))) {
            return route.fulfill({ status: 409, json: { error: duplicate } });
          }
        }
        for (const key of ["handle", "intro", "voice", "status"]) card[key] = body[key];
        card.version++;
      } else if (body.action === "note") {
        if (!ideas.some(i => i.id === body.id)) ideas.unshift({ id: body.id, body: body.body, status: "open", version: 1, created_at: Date.now()/1000 });
      } else if (body.action === "mark") {
        const idea = ideas.find(row => row.id === body.id);
        if (idea.version !== body.version) return stale();
        idea.version++;
        idea.status = body.status;
      } else app.errors.push(body.action);
      if (app.afterDrop) return route.abort("connectionreset");
    }
    const credit = person.name === attribution ? attribution : person.name + " · " + attribution;
    const result = { contributor_id: who, name: person.name, version: person.version,
      channels: channels.map(row => ({ ...row, bio: credit + ". " + (row.intro || person.intro) + " · $SYS" })) };
    if (privateView) {
      result.ideas = ideas;
      result.open_count = ideas.filter(i => i.status === "open").length;
      if (app.expires) result.expires_at = app.expires;
    }
    if (app.badReceipt && body) result.contributor_id = bid;
    return route.fulfill({ json: result });
  });
  const query = id === null ? "" : "?contributor=" + id + "&view=" + view;
  await page.goto(origin + (profiles ? "/profiles/" : "/contributors/") + query);
  await page.locator("#loading").waitFor({ state: "hidden" });
  return app;
}

for (const id of [null, "x", "f".repeat(32)]) test("no automatic substitution for " + id, async t => {
  const { page, calls } = await fixture(t, { id });
  assert.ok(await page.isVisible("#empty"));
  assert.equal(await page.inputValue("#contributor"), "");
  assert.equal(await page.getAttribute("#empty a", "href"), "/profiles/?contributor=new");
  assert.deepEqual(calls, []);
  await page.selectOption("#contributor", bid);
  await page.locator("#setup").waitFor();
  assert.equal(new URL(page.url()).searchParams.get("contributor"), bid);
  assert.ok((await page.textContent("#bio")).includes("Mika Chen"));
});

test("profiles only link saved contributors to channel setup", async t => {
  const { page } = await fixture(t, { profiles: true });
  const href = "/contributors/?contributor=" + aid + "&view=channels";
  assert.equal(await page.getAttribute("#manage-contributor", "href"), href);
  await page.fill("#name", "An unsaved edit");
  assert.equal(await page.getAttribute("#manage-contributor", "href"), null);
  await page.fill("#name", "Jules Vega");
  await page.click("#manage-contributor");
  await page.locator("#setup").waitFor();
  assert.equal(page.url(), origin + href);
});

for (const width of [1280, 390]) test("credited local setup with independent channels at " + width, async t => {
  const { page, calls, writes } = await fixture(t, { width });
  assert.equal(await page.getAttribute("#profile", "href"), "/profiles/?contributor=" + aid);
  assert.equal(await page.getAttribute("#outreach", "href"), "/outreach/?contributor=" + aid);
  const gallery = page.getByRole("link", { name: "Browse episodes" });
  assert.equal(await gallery.getAttribute("href"), "/#gallery");
  assert.equal(await gallery.getAttribute("target"), "_blank");
  assert.equal(await gallery.getAttribute("rel"), "noopener noreferrer");
  assert.ok(await page.isDisabled("#save"));
  await page.fill("#handle", "@bad");
  await page.click("#save");
  assert.match(await page.textContent("#setup-error"), /without the @/);
  await page.fill("#handle", "Studio.Jules");
  await page.fill("#intro", "I ask the question\n behind a number.");
  await page.fill("#voice", "V".repeat(241));
  await page.click("#save");
  assert.equal(writes.length, 0);
  await page.fill("#voice", "Lead with a simple question.");
  await page.check("#ready");
  assert.ok(await page.isHidden("#copy"));
  const choose = key => width > 1000 ? page.click('[data-channel="' + key + '"]') : page.selectOption("#channel", key);
  await choose("reddit");
  assert.equal(await page.inputValue("#handle"), "");
  await choose("x");
  assert.equal(await page.inputValue("#handle"), "Studio.Jules");
  const bio = "Jules Vega · Syscoin Studio. I ask the question behind a number. · $SYS";
  assert.equal(await page.textContent("#bio"), bio);
  await page.click("#save");
  await page.click("#copy");
  assert.equal(await page.evaluate(() => window.copied), bio);
  assert.deepEqual(writes, [{ action: "channel", contributor_id: aid, contributor_version: 2, channel: "x",
    version: 0, status: "ready", handle: "Studio.Jules", voice: "Lead with a simple question.", intro: "I ask the question behind a number." }]);
  assert.equal(await page.textContent("#progress"), "1 of 8 ready");
  assert.ok(calls.every(url => url === shared));
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
});

test("a changed channel requires review and preserves separately edited fields", async t => {
  const { page, writes, plans } = await fixture(t);
  await page.fill("#intro", "A local question.");
  Object.assign(plans[aid][0], { handle: "Another.handle", version: 1 });
  await page.click("#save");
  await page.locator("#conflict").waitFor();
  assert.ok(await page.isDisabled("#save"));
  assert.match(await page.textContent("#latest"), /Another.handle/);
  await page.click("#keep");
  assert.equal(await page.inputValue("#intro"), "A local question.");
  assert.equal(await page.inputValue("#handle"), "Another.handle");
  assert.equal(writes.length, 1);
  await page.click("#save");
  await page.locator("#copy").waitFor();
  assert.equal(writes[1].version, 1);
  assert.equal(writes[1].handle, "Another.handle");
});

test("edits stay with the same contributor across tabs and switching requires a choice", async t => {
  const { page, writes } = await fixture(t, { width: 320 });
  await page.fill("#handle", "Unsaved");
  await page.click("#view-ideas");
  await page.locator("#body").waitFor();
  await page.click("#view-channels");
  await page.locator("#setup").waitFor();
  assert.equal(await page.inputValue("#handle"), "Unsaved");
  page.once("dialog", popup => popup.dismiss());
  await page.selectOption("#contributor", bid);
  assert.equal(await page.inputValue("#contributor"), aid);
  assert.equal(await page.inputValue("#handle"), "Unsaved");
  assert.equal(writes.length, 0);
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
});

async function assertPrivateCleared(page) {
  assert.equal(await page.inputValue("#body"), "");
  assert.equal(await page.locator(".entry").count(), 0);
  assert.equal(await page.textContent("#open-count"), "");
  assert.equal(await page.textContent("#done-heading"), "");
  assert.equal(await page.getAttribute("#columns", "href"), null);
  assert.ok(await page.isHidden("#ideas-view"));
  assert.ok(!await page.evaluate(() => document.body.textContent.includes("Local idea from")));
  assert.ok(await page.evaluate(() => !localStorage.length && !sessionStorage.length));
}

test("locked Ideas uses the private endpoint and explicit unlock then Retry", async t => {
  const app = await fixture(t, { view: "ideas", width: 390, locked: true });
  const { page } = app;
  await assertPrivateCleared(page);
  assert.equal(await page.getAttribute("#unlock", "href"), "/attention/");
  assert.equal(await page.getAttribute("#unlock", "target"), "_blank");
  assert.ok(await page.isVisible("#retry"));
  app.locked = false;
  await page.click("#retry");
  await page.locator("#open .entry").waitFor();
  assert.ok(app.calls.every(url => url === owner));
  assert.equal(await page.locator("#open em").count(), 0);
  assert.equal(await page.getAttribute("#columns", "href"), "/columns/?contributor=" + aid);
  await page.click("#view-channels");
  await page.locator("#channels-view").waitFor();
  await assertPrivateCleared(page);
});

for (const width of [1280, 360]) test("private ideas can be saved, marked done and reopened at " + width, async t => {
  const { page, writes, calls } = await fixture(t, { view: "ideas", width });
  await page.fill("#body", "T".repeat(1201));
  await page.click("#add-note");
  assert.equal(writes.length, 0);
  const body = "Could we show the example as a diagram?";
  await page.fill("#body", body);
  await page.click("#add-note");
  await page.getByText(body, { exact: true }).waitFor();
  assert.equal(await page.inputValue("#body"), "");
  const common = { contributor_id: aid, contributor_version: 2, id: writes[0].id };
  assert.match(common.id, /^[0-9a-f]{32}$/);
  assert.deepEqual(writes, [{ ...common, action: "note", body }]);
  assert.equal(await page.textContent("#open-count"), "2");
  await page.locator("#open button").first().click();
  await page.locator("#done-heading").waitFor();
  assert.equal(await page.textContent("#open-count"), "1");
  await page.click("#done-heading");
  await page.click("#done button");
  await page.locator("#done-group").waitFor({ state: "hidden" });
  assert.deepEqual(writes.slice(1), [
    { ...common, action: "mark", status: "done", version: 1 },
    { ...common, action: "mark", status: "open", version: 2 },
  ]);
  assert.ok(calls.every(url => url === owner));
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
});

test("locking during an idea save clears fetched and typed content", async t => {
  const app = await fixture(t, { view: "ideas" }), { page } = app;
  await page.fill("#body", "A note before lock.");
  app.locked = true;
  await page.click("#add-note");
  await page.locator("#unlock").waitFor();
  await assertPrivateCleared(page);
  app.locked = false;
  await page.click("#retry");
  await page.locator("#body").waitFor();
  assert.equal(await page.inputValue("#body"), "");
});

test("expired owner access closes the private view, even with an unsaved note", async t => {
  const app = await fixture(t), { page } = app;
  app.expires = Date.now() / 1000 + 0.8;
  await page.click("#view-ideas");
  await page.locator("#body").waitFor();
  assert.match(await page.textContent("#expiry"), /Owner access ends/);
  await page.fill("#body", "A note at expiry.");
  await page.locator("#unlock").waitFor();
  await assertPrivateCleared(page);
});

test("recovery keeps one note ID and never repeats an acknowledged save", async t => {
  const app = await fixture(t, { view: "ideas" }), { page, writes } = app;
  const body = "Which detail would you explain with a chart?";
  await page.fill("#body", body);
  app.beforeDrop = true;
  await page.click("#add-note");
  await page.locator("#retry").waitFor();
  await assertPrivateCleared(page);
  app.beforeDrop = false;
  await page.click("#retry");
  await page.locator("#body").waitFor();
  assert.equal(await page.inputValue("#body"), body);
  app.afterDrop = true;
  await page.click("#add-note");
  await page.locator("#retry").waitFor();
  await assertPrivateCleared(page);
  assert.deepEqual(writes[0], writes[1]);
  await page.click("#retry");
  await page.getByText(body, { exact: true }).waitFor();
  assert.equal(await page.inputValue("#body"), "");
  assert.equal(writes.length, 2);
});

test("stale idea status uses a fresh read before the next action", async t => {
  const { page, notes, writes } = await fixture(t, { view: "ideas" });
  Object.assign(notes[aid][0], { status: "done", version: 2 });
  await page.click("#open button");
  await page.locator("#done-heading").waitFor();
  assert.equal(writes.length, 1);
  assert.match(await page.textContent("#feedback"), /changed/);
  assert.equal(await page.textContent("#open-count"), "0");
});

test("a different contributor in a save response cannot confirm an edit", async t => {
  const app = await fixture(t), { page } = app;
  app.badReceipt = true;
  await page.fill("#handle", "Jules");
  await page.click("#save");
  await page.locator("#retry").waitFor();
  assert.ok(await page.isHidden("#setup"));
  await page.click("#retry");
  await page.locator("#setup").waitFor();
  assert.equal(await page.inputValue("#handle"), "Jules");
  assert.equal(await page.inputValue("#contributor"), aid);
  assert.equal(app.writes.length, 1);
});

test("a removed channel retains its draft and cannot write it to the next channel", async t => {
  const { page, people, plans, writes } = await fixture(t);
  await page.fill("#handle", "MyLocalPlan");
  const hidden = plans[aid].shift();
  people[0].channels.shift();
  people[0].version++;
  await page.click("#reload");
  await page.locator("#retired summary").waitFor();
  assert.ok(await page.isDisabled("#save"));
  assert.equal(await page.inputValue("#handle"), "");
  assert.match(await page.textContent("#retired"), /MyLocalPlan/);
  plans[aid].unshift(hidden);
  people[0].channels.unshift("x");
  people[0].version++;
  await page.click("#reload");
  await page.click('[data-channel="x"]');
  await page.locator("#conflict").waitFor();
  assert.equal(await page.inputValue("#handle"), "MyLocalPlan");
  assert.deepEqual(writes, []);
});

for (const field of ["handle", "intro"]) test("a checked " + field + " change needs a saved plan and an explicit recheck", async t => {
  const { page, writes } = await fixture(t, { width: field === "handle" ? 1280 : 390 });
  await page.fill("#handle", "StudioJules");
  await page.check("#ready");
  await page.click("#save");
  await page.locator("#copy").waitFor();
  assert.ok(await page.isChecked("#ready"));
  await page.fill("#" + field, field === "handle" ? "NewHandle" : "I explain the next question.");
  assert.ok(!await page.isChecked("#ready"));
  assert.ok(await page.isDisabled("#ready"));
  assert.match(await page.textContent("#ready-help"), /Save as planned/);
  assert.equal(await page.textContent("#progress"), "0 of 8 ready");
  await page.click("#save");
  await page.locator("#copy").waitFor();
  assert.equal(writes[1].status, "planned");
  assert.ok(!await page.isChecked("#ready"));
  assert.ok(await page.isEnabled("#ready"));
  await page.check("#ready");
  await page.click("#save");
  await page.locator("#copy").waitFor();
  assert.equal(writes[2].status, "ready");
  assert.equal(writes[2].version, 2);
  assert.equal(await page.textContent("#progress"), "1 of 8 ready");
});

test("new plan checks follow the exact bio and handle without resetting on writer edits", async t => {
  const { page, writes, people } = await fixture(t);
  await page.check("#ready");
  await page.fill("#handle", "StudioPlan");
  assert.ok(!await page.isChecked("#ready"));
  assert.ok(await page.isEnabled("#ready"));
  await page.check("#ready");
  await page.fill("#intro", "A new intro.");
  assert.ok(!await page.isChecked("#ready"));
  await page.fill("#intro", "");
  await page.check("#ready");
  await page.click("#save");
  await page.locator("#copy").waitFor();
  await page.fill("#voice", "Use an everyday example.");
  await page.fill("#handle", " StudioPlan  ");
  await page.fill("#intro", people[0].intro);
  assert.ok(await page.isChecked("#ready"));
  await page.click("#save");
  await page.locator("#copy").waitFor();
  assert.equal(writes[1].status, "ready");
  assert.equal(writes[1].voice, "Use an everyday example.");
});

test("a duplicate checked handle stays editable and can still be saved as planned", async t => {
  const { page, plans, writes } = await fixture(t);
  Object.assign(plans[bid][0], { handle: "StudioName", status: "ready" });
  await page.fill("#handle", "studioname");
  await page.fill("#voice", "A useful note.");
  await page.check("#ready");
  await page.click("#save");
  await page.locator("#setup-error:not(:empty)").waitFor();
  assert.equal(await page.textContent("#setup-error"), duplicate);
  assert.ok(await page.isHidden("#conflict"));
  assert.ok(!await page.isChecked("#ready"));
  assert.equal(await page.inputValue("#voice"), "A useful note.");
  assert.equal(await page.inputValue("#handle"), "studioname");
  assert.equal(writes.length, 1);
  await page.click("#save");
  await page.locator("#copy").waitFor();
  assert.equal(writes[1].status, "planned");
  await page.click('[data-channel="reddit"]');
  await page.fill("#handle", "StudioName");
  await page.check("#ready");
  await page.click("#save");
  await page.locator("#copy").waitFor();
  assert.equal(writes[2].status, "ready");
});

test("merging an old check cannot certify a different profile bio", async t => {
  const { page, people, writes } = await fixture(t);
  await page.fill("#voice", "Keep it clear.");
  await page.check("#ready");
  people[0].intro = "I changed the shared contributor bio.";
  people[0].version++;
  await page.click("#save");
  await page.locator("#conflict").waitFor();
  await page.click("#keep");
  assert.ok(!await page.isChecked("#ready"));
  assert.match(await page.textContent("#bio"), /changed the shared contributor bio/);
  await page.click("#save");
  await page.locator("#copy").waitFor();
  assert.equal(writes[1].status, "planned");
  assert.equal(writes[1].contributor_version, 3);
});

test("returning to the desk picks up a shared bio change and keeps the project credit once", async t => {
  const { page, people, plans } = await fixture(t);
  await page.check("#ready");
  await page.click("#save");
  await page.locator("#copy").waitFor();
  assert.ok(await page.isChecked("#ready"));
  Object.assign(people[0], { name: attribution, version: 3 });
  Object.assign(plans[aid][0], { status: "planned", version: 2 });
  await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
  await page.locator("#reload:enabled").waitFor();
  assert.ok(!await page.isChecked("#ready"));
  await page.fill("#intro", "A project note.");
  assert.equal(await page.textContent("#bio"), "Syscoin Studio. A project note. · $SYS");
});
