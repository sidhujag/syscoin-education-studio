// node --test tests/audience_ui.cjs with playwright-core on NODE_PATH.
// Chromium runs in fresh contexts, with all requests intercepted in memory.
const { before, after, test } = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const { chromium } = require("playwright-core");
const origin = "http://localhost:39843";
const files = new Set(["audience.css","outreach.css","audience.js","syscoin-mark.svg"]);
let browser;
before(async () => { browser = await chromium.launch({ headless:true, executablePath:process.env.CHROME_PATH }); });
after(async () => browser?.close());

const note = "Only reported reader counts measure readership. Views, reach and followers are separate. " +
  "Changes in follower and subscriber totals are net changes. New followers and subscribers " +
  "require separate counts. Missing measures are unavailable. Accounts can overlap. " +
  "These figures cannot be attributed to individual authors.";
const metric = (key, label, total, previous=null) => ({
  key, label, total, previous, delta:previous == null ? null : total - previous,
});
const account = (overrides={}) => ({
  label:"Reddit", platform:"reddit", source:"Owner import", account:1, from:"2026-11-30", to:"2026-12-06",
  metrics:[metric("unique_readers","Unique readers",1420,1390), metric("views","Views",4320,5030)],
  ...overrides,
});

async function view(t, channels, width=1280) {
  const page = await browser.newPage({ viewport:{ width, height:900 }, serviceWorkers:"block", timezoneId:"America/Vancouver" });
  const errors = [];
  const app = { page, requests:0, data:{channels,note} };
  page.setDefaultTimeout(5000);
  page.on("pageerror", error => errors.push(error.message));
  t.after(async () => { await page.close(); assert.deepEqual(errors, []); });
  await page.context().route("**/*", async route => {
    const request = route.request(), target = new URL(request.url());
    if (target.origin === origin && request.method() === "GET") {
      if (target.pathname === "/api/audience" && !target.search) {
        app.requests++;
        return app.data === null ? route.fulfill({ status:503 }) : route.fulfill({ json:app.data });
      }
      if (target.pathname === "/favicon.ico") return route.fulfill({status:204});
      const file = target.pathname === "/audience/" ? "audience.html" : target.pathname.slice(1);
      if (files.has(file) || file === "audience.html") return route.fulfill({path:path.resolve("web", file)});
    }
    errors.push(request.method() + " " + target.href);
    return route.abort();
  });
  await page.goto(origin + "/audience/");
  await page.locator("#reload:enabled").waitFor();
  return app;
}

test("each account and source keeps its own period, reader counts and prior week", async t => {
  const { page, requests } = await view(t, [
    account(), account({account:2, metrics:[metric("unique_readers","Unique readers",380,380)]}),
    account({source:"Postmill",from:"2026-11-23",to:"2026-11-29",metrics:[metric("views","Views",0)]}),
  ]);
  const reports = page.locator(".report");
  assert.equal(requests, 1);
  assert.equal(await reports.count(), 3);
  const first = reports.first();
  assert.match(await first.innerText(), /Reddit · Account 1/);
  assert.match(await first.locator(".dates").innerText(), /Nov 30.*Dec 6, 2026/);
  assert.deepEqual(await first.locator("tbody tr").first().locator("td").allTextContents(), ["1,420","1,390","+30"]);
  assert.deepEqual(await first.locator("tbody tr").last().locator("td").allTextContents(), ["4,320","5,030","-710"]);
  assert.match(await reports.nth(1).innerText(), /Account 2/);
  assert.equal(await reports.nth(1).locator("td").last().textContent(), "0");
  assert.doesNotMatch(await page.locator("main").innerText(), /1,800/);
  const last = reports.last();
  assert.match(await last.innerText(), /POSTMILL/i);
  assert.match(await last.locator(".dates").innerText(), /Nov 23.*29, 2026/);
  assert.match(await last.innerText(), /Unique readers unavailable/);
  assert.deepEqual(await last.locator("td").allTextContents(), ["0","—","—"]);
  assert.equal(await page.locator("#scope").textContent(), note);
  assert.equal(await page.locator("#import").getAttribute("open"), null);
});

test("a net decrease and new subscribers remain separate observations", async t => {
  const { page } = await view(t, [account({platform:"newsletter",label:"Newsletter",metrics:[
    metric("subscribers","Subscribers",85,92), metric("new_subscribers","New subscribers",4),
  ]})]);
  const rows = page.locator("tbody tr");
  assert.deepEqual(await rows.first().locator("td").allTextContents(), ["85","92","-7"]);
  assert.deepEqual(await rows.last().locator("td").allTextContents(), ["4","—","—"]);
  assert.match(await page.locator("#scope").textContent(), /net changes/);
  assert.match(await page.locator("#scope").textContent(), /cannot be attributed to individual authors/);
});

test("empty state explains the optional import and has no synthetic engagement", async t => {
  const { page } = await view(t, [], 375);
  assert.equal(await page.locator("table").count(), 0);
  assert.equal(await page.locator("#empty").isVisible(), true);
  assert.equal(await page.locator("#import pre").isVisible(), true);
  const instructions = await page.locator("#import").innerText();
  assert.match(instructions, /python3 -m studio\.audience import week\.json/);
  assert.match(instructions, /seven completed UTC days/);
  for (const field of ["from","to","channels","platform","account","metrics","total","previous"]) {
    assert.ok(instructions.includes(field));
  }
  for (const link of ["/","/outreach/","/profiles/"]) {
    assert.equal(await page.locator('nav a[href="' + link + '"]').isVisible(), true);
  }
  await page.locator(".keys summary").click();
  assert.match(await page.locator(".keys").innerText(), /discord, telegram/);
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
});

test("an unavailable or malformed response never replaces reports with made-up zeroes", async t => {
  const app = await view(t, null);
  const { page } = app;
  assert.equal(await page.locator("#error").isVisible(), true);
  assert.equal(await page.locator("#empty").isVisible(), false);
  app.data = {channels:[account()],note};
  await page.click("#reload");
  await page.locator("table").waitFor();
  for (const invalid of [null,{channels:[account({metrics:[metric("views","Views",null)]})]}]) {
    app.data = invalid;
    await page.click("#reload");
    await page.locator("#error").waitFor();
    assert.match(await page.locator("#error").innerText(), /last reports/);
    assert.equal(await page.locator("td").first().textContent(), "1,420");
  }
  assert.equal(app.requests, 4);
});

test("wide values stay intact from phone to desktop", async t => {
  const { page } = await view(t, [account({metrics:[
    metric("returning_readers","Returning readers",Number.MAX_SAFE_INTEGER,1),
    metric("views","Views",Number.MAX_SAFE_INTEGER,4000000000000000),
    metric("impressions","Impressions",0,Number.MAX_SAFE_INTEGER),
  ]})], 320);
  for (const width of [320,375,768,851,941,1024,1280]) {
    await page.setViewportSize({width,height:800});
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth &&
      [...document.querySelectorAll("td")].every(cell => {
        const range = document.createRange();
        range.selectNodeContents(cell);
        return range.getClientRects().length === 1;
      })), "A count wrapped or overflowed at " + width + "px");
  }
  assert.equal(await page.locator("td").first().textContent(), "9,007,199,254,740,991");
  assert.equal(await page.locator("td").last().textContent(), "-9,007,199,254,740,991");
});
