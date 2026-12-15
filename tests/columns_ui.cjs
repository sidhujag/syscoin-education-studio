// node --test tests/columns_ui.cjs with playwright-core and optionally CHROME_PATH.
// Every request is intercepted. No Studio instance or system clipboard is used.
const {test, before, after} = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const {chromium} = require("playwright-core");
const origin = "http://localhost:39857", id = "a".repeat(32), other = "b".repeat(32);
const author = {id, version: 3, name: "River", series: "Weekend walks", intro: "Questions about shared spaces."};
const body = "Where’s a good place for a quiet walk?\n\nWhat changes after the first snow?";
let browser;
before(async () => { browser = await chromium.launch({headless: true, executablePath: process.env.CHROME_PATH}); });
after(async () => browser?.close());

async function fixture(t, {width = 1280, height = 820, query = "", legacy = false, offline = false, data} = {}) {
  const page = await browser.newPage({viewport: {width, height}, isMobile: width < 600, hasTouch: width < 600, serviceWorkers: "block"});
  const errors = [];
  page.setDefaultTimeout(5000);
  page.on("pageerror", error => errors.push(error.message));
  t.after(async () => { await page.close(); assert.deepEqual(errors, []); });
  const app = {page, offline, reads: 0,
    data: data || {profiles: [{name: "Feed"}], contributors: [{...author}, {...author, id: other, name: "Fern"}],
      starters: [{name: "Starter"}], attribution: "Syscoin education · AI-assisted"},
    copied: () => page.evaluate(() => window.copies),
    guarded: () => page.evaluate(() => !window.dispatchEvent(new Event("beforeunload", {cancelable: true}))),
    async shot(name) {
      if (process.env.COLUMNS_UI_SHOTS) await page.screenshot({path: path.join(process.env.COLUMNS_UI_SHOTS, name+".png"), fullPage: true});
    }
  };
  await page.addInitScript(noClipboard => {
    window.copies = [];
    if (noClipboard) {
      window.AbortController = undefined;
      Element.prototype.replaceChildren = undefined;
    }
    Object.defineProperty(navigator, "clipboard", {value: noClipboard ? undefined :
      {writeText: async text => { window.copies.push(text); }}});
  }, legacy);
  const files = {"/columns/": "columns.html", "/columns.css": "columns.css", "/columns.js": "columns.js",
    "/outreach.css": "outreach.css", "/syscoin-mark.svg": "syscoin-mark.svg"};
  await page.context().route("**/*", async route => {
    const req = route.request(), url = new URL(req.url());
    if (url.origin === origin && req.method() === "GET") {
      if (files[url.pathname]) return route.fulfill({path: path.join(__dirname, "../web", files[url.pathname])});
      if (url.href === origin+"/api/profiles" && !req.postData()) {
        app.reads++;
        if (app.wait) await app.wait;
        if (app.offline) return route.fulfill({status: 503, json: {error: "Profiles unavailable"}});
        return route.fulfill({json: app.data});
      }
    }
    errors.push(req.method()+" "+url.href);return route.abort();
  });
  await page.goto(origin+"/columns/"+query);
  await page.waitForSelector("#reload:enabled");
  return app;
}
const waitText = (page, selector, text) => page.locator(selector).filter({hasText: text}).waitFor();
const verifyFits = async page => assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));

for (const [width,height] of [[1280,820],[390,844],[320,568]]) test("local column at "+width+"px uses only a verified byline and the writer’s text", async t => {
  const app = await fixture(t, {width, height, query:"?contributor="+id}), {page} = app;
  assert.equal(await page.locator("#contributor option").count(), 3);
  assert.equal(await page.inputValue("#contributor"), id);
  assert.equal(await page.textContent("#series"), author.series);
  assert.equal(await page.textContent("#intro"), author.intro);
  assert.equal(await page.getAttribute("#add","href"), "/profiles/?contributor=new");
  assert.equal(await page.getAttribute("#add","target"), "_blank");
  assert.ok(await page.isDisabled("#copy"));
  await page.fill("#note", body);
  const idea = await page.textContent("#idea");
  await page.click("#next");
  assert.notEqual(await page.textContent("#idea"), idea);
  assert.equal(await page.inputValue("#note"), body);
  assert.equal(await page.textContent("#preview-note"), body);
  assert.equal(await page.textContent("#credit"), "River · Syscoin Studio");
  assert.equal(app.reads, 1);
  assert.ok(await app.guarded());
  await verifyFits(page);
  await app.shot("column-"+width);
  await page.click("#copy");
  await waitText(page, "#status", "Copied with credit.");
  assert.deepEqual(await app.copied(), [body+"\n\nRiver · Syscoin Studio"]);
  assert.equal(app.reads, 2);
  assert.equal(await app.guarded(), false);
  await page.selectOption("#contributor", other);
  assert.equal(await page.inputValue("#note"), body);
  assert.equal(page.url(), origin+"/columns/?contributor="+other);
  assert.ok(await app.guarded());
  await page.selectOption("#contributor", "");
  await page.click("#copy");
  assert.equal((await app.copied())[1], body+"\n\nSyscoin Studio");
  assert.equal(app.reads, 2);
  assert.equal(page.url(), origin+"/columns/");
  assert.deepEqual(await page.evaluate(() => [localStorage.length, sessionStorage.length, document.cookie]), [0,0,""]);
});

test("generic writing works with a legacy feed-only response, confirmed clearing and literal preview text", async t => {
  const app = await fixture(t, {data:{profiles:[{name:"A named channel"}]}}), {page} = app;
  const text = "<img src=x>\n\nA question about art.";
  await page.fill("#note", text);
  assert.equal(await page.locator("#preview img").count(), 0);
  assert.equal(await page.textContent("#preview-note"), text);
  assert.equal(await page.textContent("#credit"), "Syscoin Studio");
  assert.equal(await page.locator("#contributor option").count(), 1);
  page.once("dialog", dialog => dialog.dismiss());
  await page.click("#clear");
  assert.equal(await page.inputValue("#note"), text);
  await page.click("#copy");
  assert.deepEqual(await app.copied(), [text+"\n\nSyscoin Studio"]);
  await page.fill("#note", "An edit after copying.");
  assert.ok(await app.guarded());
  page.once("dialog", dialog => dialog.accept());
  await page.click("#clear");
  assert.equal(await page.inputValue("#note"), "");
  assert.equal(await app.guarded(), false);
  assert.ok(await page.isDisabled("#copy"));
});

test("unknown, malformed or ambiguous bookmarks never default to a project credit", async t => {
  const app = await fixture(t, {query:"?contributor="+"9".repeat(32)}), {page} = app;
  for (const query of [null,"?contributor=", "?contributor=invalid", "?contributor="+id+"&contributor="+other]) {
    if (query) await page.goto(origin+"/columns/"+query);
    await waitText(page, "#profile-status", "unavailable");
    await page.fill("#note", body);
    assert.equal(await page.textContent("#credit"), "");
    assert.ok(await page.isDisabled("#copy"));
    assert.deepEqual(await app.copied(), []);
    // Clearing via input avoids suppressing a real unsaved-edit prompt during navigation.
    await page.fill("#note", "");
  }
  await page.selectOption("#contributor", id);
  assert.equal(await page.textContent("#credit"), "River · Syscoin Studio");
});

test("a version change or a changed name blocks copy until the writer reviews the byline", async t => {
  const app = await fixture(t, {query:"?contributor="+id}), {page} = app;
  await page.fill("#note", body);
  app.data.contributors[0].version++;
  await page.click("#copy");
  await page.waitForSelector("#accept:enabled");
  assert.deepEqual(await app.copied(), []);
  assert.ok(await page.isDisabled("#copy"));
  await page.click("#accept");
  app.data.contributors[0].name = "Dawn";
  await page.click("#copy");
  await waitText(page, "#profile-status", "Dawn");
  await page.click("#accept");
  assert.deepEqual(await app.copied(), []);
  assert.equal(await page.inputValue("#note"), body);
  await page.click("#copy");
  await waitText(page, "#status", "Copied with credit.");
  assert.deepEqual(await app.copied(), [body+"\n\nDawn · Syscoin Studio"]);
  app.data.contributors.shift();
  await page.click("#copy");
  await waitText(page, "#profile-status", "unavailable");
  assert.equal(await page.textContent("#credit"), "");
  assert.equal((await app.copied()).length, 1);
});

test("editing during a byline check cannot copy stale text, and offline retry preserves the draft", async t => {
  const app = await fixture(t, {query:"?contributor="+id}), {page} = app;
  await page.fill("#note", body);
  let release;
  app.wait = new Promise(resolve => {release = resolve;});
  const requested = page.waitForRequest(r => r.url()===origin+"/api/profiles");
  await page.click("#copy");await requested;
  assert.ok(await page.isDisabled("#contributor"));
  await page.fill("#note", "Updated note");
  release();
  await waitText(page, "#status", "note changed");
  assert.deepEqual(await app.copied(), []);
  app.offline = true;
  await page.click("#copy");
  await waitText(page, "#profile-status", "verify");
  assert.deepEqual(await app.copied(), []);
  assert.equal(await page.inputValue("#note"), "Updated note");
  app.offline = false;
  await page.click("#reload");await page.waitForSelector("#copy:enabled");
  await page.click("#copy");
  await waitText(page, "#status", "Copied with credit.");
  assert.deepEqual(await app.copied(), ["Updated note\n\nRiver · Syscoin Studio"]);
});

test("legacy profile check and manual copy work without Clipboard API, AbortController or replaceChildren", async t => {
  const app = await fixture(t, {query:"?contributor="+id, legacy:true, width:320, height:568}), {page} = app;
  await page.fill("#note", body);await page.click("#copy");
  await page.waitForSelector("#manual");
  const selected = await page.locator("#manual").evaluate(field => field.value.slice(field.selectionStart,field.selectionEnd));
  assert.equal(selected, body+"\n\nRiver · Syscoin Studio");
  assert.equal(app.reads, 2);
  await verifyFits(page);
  await page.fill("#note","Updated draft");
  assert.ok(await page.isHidden("#manual"));
  assert.equal(await page.inputValue("#manual"),"");
  assert.ok(await app.guarded());
});

test("a slow or missing roster preserves the requested writer and never authorizes an alternate byline", async t => {
  const app = await fixture(t, {query:"?contributor="+id, offline:true}), {page} = app;
  await page.fill("#note", "Please keep this.");
  assert.equal(await page.textContent("#credit"), "");
  assert.ok(await page.isDisabled("#copy"));
  app.offline = false;
  await page.click("#reload");await page.waitForSelector("#copy:enabled");
  assert.equal(await page.inputValue("#contributor"), id);
  assert.equal(await page.inputValue("#note"), "Please keep this.");
  app.data.contributors.push({...author, name:"Unexpected duplicate"});
  await page.click("#copy");
  await waitText(page,"#profile-status","verify");
  assert.deepEqual(await app.copied(), []);
  assert.equal(await page.textContent("#credit"), "");
  await page.click("#review");
  assert.equal(await page.evaluate(()=>document.activeElement.id),"contributor");
});

test("long profile fields and pasted text fit narrow, landscape and desktop widths", async t => {
  const person = {...author, name:"N".repeat(42), series:"S".repeat(55), intro:"I".repeat(90)};
  const app = await fixture(t, {query:"?contributor="+id, data:{contributors:[person]}, width:320, height:360});
  const {page} = app, long = "ab".repeat(600);
  await page.fill("#note",long);
  for (const width of [320,360,480,680,761,840,1050,1320]) {
    await page.setViewportSize({width,height:width<680 ? 360 : 760});
    await verifyFits(page);
    assert.equal(await page.textContent("#credit"),person.name+" · Syscoin Studio");
  }
  await page.click("#copy");
  await waitText(page,"#status","Copied with credit.");
  assert.deepEqual(await app.copied(), [long+"\n\n"+person.name+" · Syscoin Studio"]);
});
