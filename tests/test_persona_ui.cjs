// Run with playwright-core on NODE_PATH. Every request is fulfilled from this fixture.
const { test, before, after } = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const { chromium } = require("playwright-core");
const base = "http://localhost:39835", url = base + "/personas/?desk=";
let browser;
before(async () => { browser = await chromium.launch({ headless:true, executablePath:process.env.CHROME_PATH }); });
after(async () => browser?.close());

async function fixture(t, selected="first") {
  const page = await browser.newPage({ serviceWorkers:"block", viewport:{width:390,height:850} });
  page.setDefaultTimeout(5000);
  const errors = [], writes = [];
  page.on("pageerror", error => errors.push(error.message));
  t.after(async () => { await page.close(); assert.deepEqual(errors, []); });
  const app = { page, writes, desks:["first","second"].map(id => ({
    id, name:id, beat:"Cover " + id, voice:"Initial " + id, hours:12, mode:"openai", enabled:true, notes:[],
  })) };
  const receipts = new Set();
  await page.context().route("**/*", async route => {
    const request = route.request(), target = new URL(request.url());
    const pathname = target.pathname;
    if (target.origin === base) {
      if (pathname === "/favicon.ico") return route.fulfill({ status:204 });
      if (["/personas/","/personas.css","/personas.js"].includes(pathname))
        return route.fulfill({ path:path.resolve("web", pathname === "/personas/" ? "personas.html" : pathname.slice(1)) });
      if (pathname === "/api/personas")
        return route.fulfill({ json:{ personas:app.desks, openai_available:true, model_provider:"api" } });
      if (request.method() === "POST") {
        const body = request.postDataJSON();
        writes.push(body);
        const desk = app.desks.find(d => d.id === body.id);
        if (desk && pathname === "/api/personas/config") {
          for (const field of Object.keys(body.expected)) desk[field] = body[field];
          if (app.hold) await app.hold;
          return route.fulfill({ json:{ saved:true } });
        }
        if (desk && pathname === "/api/personas/note") {
          if (!receipts.has(body.request_id)) desk.notes.push({ body:body.body, mode:body.mode });
          receipts.add(body.request_id);
          if (app.drop) { app.drop = false; return route.abort("connectionreset"); }
          return route.fulfill({ status:201, json:{ saved:true } });
        }
      }
    }
    errors.push(request.method() + " " + target.href);
    await route.abort();
  });
  await page.goto(url + selected);
  await page.locator("[data-editor=first]").waitFor();
  return app;
}
const choose = (page,id) => page.click("[data-editor=" + id + "]");
const refresh = page => page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));

test("polls merge an owner pause while a late save leaves a newer voice draft on its own desk", async t => {
  const app = await fixture(t), { page, writes, desks } = app;
  await page.click("details.settings summary");
  await page.fill("#voice", "Submitted version");
  desks[0].enabled = false;
  await refresh(page);
  await page.locator("#schedule-state").filter({ hasText:"paused" }).waitFor();
  assert.equal(await page.isChecked("#enabled"), false);
  let release;
  app.hold = new Promise(resolve => { release = resolve; });
  try {
    await Promise.all([page.waitForRequest(base + "/api/personas/config"), page.click("#save")]);
    assert.deepEqual(writes[0].expected, { voice:"Initial first" });
    assert.equal(Object.hasOwn(writes[0],"enabled"), false);
    assert.equal(Object.hasOwn(writes[0],"hours"), false);
    await page.fill("#voice", "My newer draft");
    await choose(page, "second");
    assert.equal(await page.inputValue("#voice"), "Initial second");
    const loaded = page.waitForResponse(base + "/api/personas");
    release();
    await loaded;
  } finally { release(); }
  await choose(page, "first");
  await page.locator("#config-status").filter({hasText:"saved"}).waitFor();
  assert.equal(await page.inputValue("#voice"), "My newer draft");
  await page.click("#save");
  await page.locator("#voice-copy").filter({ hasText:"My newer draft" }).waitFor();
  assert.deepEqual(writes[1].expected, { voice:"Submitted version" });
  assert.equal(desks[0].enabled, false);
  assert.equal(desks[1].voice, "Initial second");
});

test("a lost notebook receipt survives reload and does not suppress a later intentional repeat", async t => {
  const app = await fixture(t), { page, writes } = app;
  const note = "Check the block height against the source.";
  app.drop = true;
  await page.fill("#note", note);
  await page.click("#add-note");
  await page.locator("#note-status.error").waitFor();
  assert.ok(writes[0].request_id);
  assert.ok(!await page.evaluate(text => JSON.stringify(sessionStorage).includes(text), note));
  await page.reload();
  for (let i=0; i<2; i++) {
    await page.fill("#note", note);
    await page.click("#add-note");
    await page.waitForFunction(() => !document.querySelector("#note").value && !document.querySelector("#add-note").disabled);
  }
  assert.equal(writes[1].request_id, writes[0].request_id);
  assert.notEqual(writes[2].request_id, writes[0].request_id);
  assert.equal(app.desks[0].notes.length, 2);
});

test("a missing bookmark and a removed editor never fall through to another desk", async t => {
  const { page, desks, writes } = await fixture(t, "removed");
  await page.locator("#connection").filter({ hasText:"unavailable" }).waitFor();
  assert.equal(await page.isVisible("#editor"), false);
  await choose(page, "second");
  await page.fill("#note", "Only for the second desk");
  const second = desks.pop();
  await refresh(page);
  await page.locator("#connection").filter({ hasText:"unavailable" }).waitFor();
  assert.equal(await page.isEnabled("#add-note"), false);
  await choose(page, "first");
  assert.equal(await page.inputValue("#note"), "");
  desks.push(second);
  await refresh(page);
  await choose(page, "second");
  assert.equal(await page.inputValue("#note"), "Only for the second desk");
  assert.deepEqual(writes, []);
});
