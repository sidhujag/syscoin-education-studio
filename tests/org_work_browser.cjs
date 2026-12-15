// node --test tests/org_work_browser.cjs with playwright-core on NODE_PATH.
// All requests are intercepted. Set WORK_SHOTS to an existing directory for 390/1200 captures.
const {before, after, test} = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const {chromium} = require("playwright-core");
const origin = "http://localhost:39845";
const now = 1797307500;
let browser;
before(async () => { browser = await chromium.launch({headless: true, executablePath: process.env.CHROME_PATH}); });
after(async () => browser?.close());

const staff = [
  ["keiko", "Keiko Tann", "Testnet reliability engineer"],
  ["remy", "Remy Calder", "Observability engineer"],
  ["flint", "Flint Ochoa", "Protocol engineer"],
  ["nyx", "Nyx Feld", "Runtime engineer"],
  ["bina", "Bina Voss", "Merged mining engineer"],
  ["romi", "Romi Tejada", "Marketing lead", "marketing"]
].map(([id, name, role, sector = "engineering"]) => ({id, name, role, sector, rank: "member"}));
function item(id, kind, member, title, body, extra = {}) {
  const person = staff[member];
  return {
    id, kind, member_id: person.id, name: person.name, sector: person.sector, title, body,
    created_at: now - 60 * (107 - id) ** 2 * 3, version: 1, chart: null, reader: "",
    source_code: "", input_data: "", output: "", ok: null, sources: [], ...extra
  };
}
const labels = Array.from({length: 9}, (_, i) => "Run " + (i + 1));
function savedChart(type, unit, values) {
  const chart = {type, unit, labels, values};
  const data = JSON.stringify(chart);
  return {chart, ok: true, source_code: "return data", input_data: data, output: data};
}
const fixtures = [
  item(106, "chart", 0, "Recovery time after a restart", "Simulated restarts with a fixed set of peers.", {
    version: 3, ...savedChart("line", "seconds", [12, 10, 11, 7, 8, 5, 6, 4, 3]),
    sources: [{title: "Example fixture", url: "https://docs.example.org/fixture"}]
  }),
  item(105, "program", 1, "Compare two latency samples", "The script compares median response times for two batches of requests. It keeps failed calls out of the median and lists them separately so slow and missing responses stay distinct.", {
    version: 2, input_data: '{"a":[32,23,null,36],"b":[17,19,22]}',
    source_code: "a = sorted([n for n in data['a'] if n != None])\nb = sorted([n for n in data['b'] if n != None])\n" +
      "return {'delta': b[1] - a[1], 'failures': [len(data['a']) - len(a), len(data['b']) - len(b)]}",
    output: '{"delta":-13,"failures":[1,0]}', ok: true
  }),
  item(104, "proposal", 2, "Keep the last checkpoint on disk", "Save the checkpoint before asking for the next batch. A stopped sync can then pick up where it left off.\n\nThe proposed test interrupts a batch twice and checks the restored height both times."),
  item(103, "design", 3, "What a failed call should show", "Group failures by the point where execution stopped. Show the input and return value side by side, with a link to inspect the raw trace."),
  item(102, "chart", 4, "Work queued per round", "A short simulation of the queue under uneven load.", {
    ...savedChart("bars", "jobs", [3, 4, 2, 6, 5, 8, 6, 4, 3])
  }),
  item(101, "brief", 0, "A smaller testnet rehearsal", "Run the first rehearsal with two independent operators. Each records its start time, the first header it accepts and the moment it reaches the tip. Compare the logs before widening the test."),
  item(100, "brief", 5, "Release notes", "Draft outline for a wider audience.")
];
const previous = {...fixtures[0], version: 2, id: 88, title: "Earlier restart test", body: "An earlier trial."};

async function view(t, width = 1200, items = fixtures, archive = false) {
  const page = await browser.newPage({viewport: {width, height: 1400}, serviceWorkers: "block", timezoneId: "UTC"});
  const errors = [];
  page.setDefaultTimeout(3000);
  page.on("pageerror", error => errors.push(error.message));
  t.after(async () => { await page.close(); assert.deepEqual(errors, []); });
  await page.context().route("**/*", route => {
    const url = new URL(route.request().url());
    if (url.origin === origin) {
      if (url.pathname === "/") return route.fulfill({contentType: "text/html", body:
        '<!doctype html><html lang="en"><meta charset="utf-8"><link rel="stylesheet" href="/dashboard.css">' +
        '<link rel="stylesheet" href="/org-work.css"><link rel="stylesheet" href="/org-stories.css"><title>Gallery fixture</title>' +
        '<main style="margin:14px 10px" id="host"></main><script src="/org-portraits.js"></script>' +
        '<script src="/org-stories.js"></script><script src="/org-work.js"></script></html>'});
      if (url.pathname === "/favicon.ico") return route.fulfill({status: 204});
      if (["/dashboard.css", "/org-work.js", "/org-work.css", "/org-portraits.js", "/org-stories.css", "/org-stories.js"].includes(url.pathname))
        return route.fulfill({path: path.resolve("web", url.pathname.slice(1))});
    }
    errors.push(url.href);
    return route.abort();
  });
  await page.goto(origin);
  await page.evaluate(async data => {
    const {items, staff, now, previous, archive} = data;
    window.fixture = {items, staff, now, requests: [], actions: [], copied: [], selected: []};
    const f = window.fixture;
    Object.defineProperty(navigator, "clipboard", {value: {
      writeText: async code => { if (f.noCopy) throw Error(); f.copied.push(code); }
    }});
    window.work = window.StudioWork.mount(document.getElementById("host"), {
      request: async url => {
        f.requests.push(url);
        if (f.offline) throw Error();
        const query = new URL(url, location.origin).searchParams;
        const sector = query.get("sector"), id = Number(query.get("history"));
        if (f.hold === url) await new Promise(resolve => { f.resume = resolve; });
        if (url.startsWith("/organization/replay?")) {
          if (f.conflict) throw Object.assign(new Error(f.conflict), {status:409});
          return f.replay;
        }
        if (id && f.historyOffline) throw Error("History unavailable");
        if (archive) {
          const before = Number(query.get("before"));
          const all = [...f.items].sort((a, b) => b.id - a.id);
          const exact = all.find(x => x.id === id);
          let rows;
          if (id) {
            rows = exact ? all.filter(x => x.root === exact.root && x.id !== id) : [];
            if (exact && !before) rows.unshift(exact);
          } else {
            rows = all.filter((x, i) => (sector === "all" || x.sector === sector)
              && all.findIndex(y => y.root === x.root) === i
              && (!query.has("kind") || x.kind === query.get("kind")));
          }
          if (before) rows = rows.filter(x => x.id < before);
          return {items: rows.slice(0, 30), next_before: rows.length > 30 ? rows[29].id : null};
        }
        if (id === 88 || id === 106) {
          const latest = items.find(i => i.id === 106);
          return {items: id === 88 ? [previous, latest] : [latest, previous]};
        }
        return {items: f.items.filter(x => id ? id === x.id : sector === "all" || x.sector === sector)};
      },
      select: id => f.selected.push(id),
      act: async payload => {
        f.actions.push(payload);
        if (f.holdSend) await new Promise(resolve => { f.receipt = resolve; });
        return {ok: !f.failSend};
      }
    });
    await work.update(staff, "flint", now);
  }, {staff, items, now, previous, archive});
  return page;
}
async function fits(page) {
  const sizes = await page.evaluate(() => [document.documentElement, document.querySelector(".org-work")]
    .map(node => [node.scrollWidth, node.clientWidth]));
  for (const [actual, available] of sizes) assert.ok(actual <= available + 1, actual + " exceeds " + available);
}
for (const width of [320, 390, 1200]) test("gallery and detail at " + width, async t => {
  const page = await view(t, width);
  assert.equal(await page.locator(".ow-card").count(), 6);
  assert.equal(await page.locator(".ow-card pre,.ow-card a").count(), 0);
  assert.deepEqual(await page.evaluate(() => fixture.requests), ["/organization/work?sector=engineering"]);
  await fits(page);
  if (process.env.WORK_SHOTS && width >= 390) {
    const height = await page.locator(".ow-card").nth(width === 390 ? 1 : 5)
      .evaluate(node => Math.ceil(node.getBoundingClientRect().bottom + 16));
    await page.screenshot({path: path.join(process.env.WORK_SHOTS, "work-" + width + ".png"),
      clip: {x: 0, y: 0, width, height: Math.min(height, 1380)}});
  }
  await page.getByLabel("Find work").fill("restart");
  assert.equal(await page.locator(".ow-card").count(), 1);
  await page.getByRole("button", {name: "View Keiko Tann"}).click();
  assert.deepEqual(await page.evaluate(() => fixture.selected), ["keiko"]);
  await page.getByRole("button", {name: /Inspect Recovery/}).click();
  await page.getByText("Data table (9)").click();
  assert.equal(await page.locator(".ow-detail tbody tr").count(), 9);
  assert.equal(await page.locator(".ow-detail tbody tr").last().locator("td").innerText(), "3");
  assert.match(await page.locator(".ow-article").innerText(), /No independent verification/);
  assert.match(await page.locator(".ow-article").innerText(), /Input JSON · Example data/);
  assert.match(await page.locator(".ow-article").innerText(), /Local test passed/);
  await page.evaluate(() => work.update(fixture.staff, "keiko", fixture.now + 2));
  await page.getByRole("button", {name: "View Keiko Tann"}).click();
  assert.deepEqual(await page.evaluate(() => fixture.selected), ["keiko", "keiko"]);
  assert.equal(await page.locator(".ow-sources a").isVisible(), false);
  await page.getByText("Sources (1)").click();
  await fits(page);
  await page.getByText("Back to work").click();
  assert.equal(await page.getByLabel("Find work").inputValue(), "restart");
  await page.getByText("Clear filters").click();
  await page.getByLabel("Author", {exact: true}).selectOption("keiko");
  await page.getByLabel("Work type").selectOption("brief");
  assert.equal(await page.locator(".ow-card h3").innerText(), fixtures[5].title);
  if (width >= 1200) await page.getByRole("button", {name: "Marketing"}).click();
  else await page.getByLabel("Team", {exact: true}).filter({visible: true}).selectOption("marketing");
  await page.getByText("Release notes", {exact: true}).waitFor();
  assert.equal(await page.locator(".ow-card").count(), 1);
  await fits(page);
});

test("version-specific drafts, exact references, duplicate prevention and uncertain receipts", async t => {
  const page = await view(t, 390);
  await page.evaluate(() => work.open("88"));
  const field = page.locator("textarea");
  const version = page.getByRole("combobox", {name: "Version"});
  const send = page.getByText("Send feedback", {exact: true});
  assert.equal(await page.locator(".ow-article h2").innerText(), previous.title);
  assert.equal(await version.inputValue(), "88");
  assert.deepEqual(await version.locator("option").allTextContents(), ["Version 3 · Latest", "Version 2"]);
  await field.fill("Please include the original baseline.");
  await version.selectOption("106");
  assert.equal(await field.inputValue(), "");
  await field.fill("x".repeat(1300));
  await page.evaluate(() => { fixture.holdSend = true; });
  await send.click();
  await page.locator("form").evaluate(form => form.requestSubmit());
  await version.selectOption("88");
  assert.equal(await field.inputValue(), "Please include the original baseline.");
  await version.selectOption("106");
  assert.equal(await field.isDisabled(), true);
  await page.evaluate(() => fixture.receipt());
  await page.getByText("Feedback sent to Keiko Tann.").waitFor();
  assert.equal(await field.inputValue(), "");
  assert.deepEqual(await page.evaluate(() => fixture.actions), [
    {action: "message", member_id: "keiko", body: ("Work #106\n\n" + "x".repeat(1200)).slice(0, 1200)}
  ]);
  await version.selectOption("88");
  await page.evaluate(() => { fixture.failSend = true; fixture.holdSend = false; });
  await send.click();
  await page.getByText(/Delivery unconfirmed/).waitFor();
  assert.equal(await field.inputValue(), "Please include the original baseline.");
  await page.evaluate(() => work.update(fixture.staff.filter(member => member.id !== "keiko"), null, fixture.now + 3));
  assert.equal(await field.count(), 0);
  await page.evaluate(() => work.update(fixture.staff, "flint", fixture.now + 6));
  assert.equal(await field.inputValue(), "Please include the original baseline.");
  assert.equal(await page.evaluate(() => fixture.actions[1].body), "Work #88\n\nPlease include the original baseline.");
  await fits(page);
});

test("program, generated content and references stay text-only until the owner takes an action", async t => {
  const sample = '<img src="https://images.example.org/a" onerror="window.ran = 1"><style>body{display:none}</style>';
  const program = {...fixtures[1], reader: "rpc", body: sample, name: sample, title: sample, input_data: JSON.stringify({sample}),
    source_code: "print('" + sample + "')\n", output: sample + "a".repeat(800),
    sources: ["https://docs.example.org/real", "http://docs.example.org/plain", "https://localhost/page",
      "https://127.0.0.1/page", "https://docs.example.org/unverified", "https://a:b@docs.example.org/",
      "file:///tmp", "javascript:window.ran=1"].map(url => ({url, title: sample, verified: !url.endsWith("unverified")}))};
  const page = await view(t, 320, [program]);
  await fits(page);
  await page.evaluate(() => work.open(105));
  assert.equal(await page.locator(".ow-article pre:visible").count(), 0);
  assert.match(await page.locator(".ow-article").innerText(), /One local run/);
  for (const label of ["Source code", "Input JSON · RPC samples", "Output", "Sources (1)"]) {
    await page.getByText(label, {exact: true}).click();
  }
  assert.equal(await page.locator(".ow-article a").count(), 1);
  assert.equal(await page.locator(".ow-article a").getAttribute("href"), "https://docs.example.org/real");
  assert.equal(await page.locator(".org-work img,.org-work script,.org-work style").count(), 0);
  assert.equal(await page.locator(".ow-article code").textContent(), program.source_code);
  assert.equal(await page.evaluate(() => window.ran), undefined);
  await page.getByText("Copy program").click();
  assert.deepEqual(await page.evaluate(() => fixture.copied), [program.source_code]);
  await page.evaluate(() => { fixture.noCopy = true; });
  await page.getByText("Copy program").click();
  await page.getByText(/manually/).waitFor();
  await fits(page);
});

test("mixed signs, zeros, long labels and malformed chart data", async t => {
  const chart = (id, values, type = "bars") => ({
    ...fixtures[4], id, title: "Chart " + id,
    chart: {type, values, unit: "k".repeat(100), labels: values.map((_, i) => "<b>" + "A".repeat(100) + i)}
  });
  const page = await view(t, 320, [chart(1, [-1, 0, 2]), chart(2, [0]), chart(3, [3, 3], "line"),
    chart(4, [Number.MAX_VALUE, -Number.MAX_VALUE], "line"), chart(5, [null]), chart(6, Array(37).fill(1))]);
  const bars = await page.locator('[data-work="1"] rect').evaluateAll(nodes => nodes.map(n => n.getBBox().height));
  assert.equal(bars[1], 0);
  assert.ok(Math.abs(bars[2] - 2 * bars[0]) < 0.01);
  assert.equal(await page.locator('[data-work="2"] rect').getAttribute("height"), "0");
  assert.equal(await page.locator(".ow-plot").count(), 4);
  assert.equal(await page.getByText("Chart unavailable.").count(), 2);
  assert.doesNotMatch(await page.locator(".ow-grid").innerHTML(), /NaN|Infinity|<b>/);
  await fits(page);
  await page.evaluate(() => work.open(1));
  await page.getByText("Data table (3)").click();
  await fits(page);
});

test("failed chart checks stay distinct from untested programs and author claims", async t => {
  const page = await view(t, 390, [
    {...fixtures[4], chart: null, ok: false, output: "Check the data", source_code: "return data"},
    {...fixtures[1], ok: null, reader: "activity"}
  ]);
  assert.match(await page.locator('[data-work="102"]').innerText(), /Local test failed/);
  assert.match(await page.locator('[data-work="105"]').innerText(), /No local test · Internal workload/);
  assert.equal(await page.locator(".ow-plot").count(), 0);
  await page.evaluate(() => work.open(102));
  await page.getByText("Output", {exact: true}).click();
  assert.match(await page.locator(".ow-article").innerText(), /Check the data/);
  assert.doesNotMatch(await page.locator(".ow-article").innerText(), /One local run|passed/);
});

test("only an authored storyboard revision opens the reader and keeps the existing work feedback", async t => {
  const story = {frames: [
    {scene: "workshop", member_ids: ["keiko", "flint"], caption: "An imaginary first frame."},
    {scene: "studio", member_ids: ["flint"], caption: "A second frame."}
  ]};
  const page = await view(t, 320, [{...fixtures[0], kind: "storyboard", chart: null, story},
    {...fixtures[2], story}]);
  assert.equal(await page.locator(".os-story").count(), 0);
  await page.getByLabel("Work type").selectOption("storyboard");
  assert.equal(await page.locator(".ow-card").count(), 1);
  await page.locator(".ow-inspect").click();
  assert.equal(await page.locator(".os-story").count(), 1);
  await page.getByRole("button", {name: "Next frame"}).click();
  assert.equal(await page.locator(".os-current .studio-portrait").count(), 1);
  await page.evaluate(() => work.update(fixture.staff.filter(x => x.id !== "flint"), null, fixture.now + 2));
  assert.equal(await page.locator(".os-current .studio-portrait").count(), 0);
  assert.match(await page.locator(".os-current").innerText(), /A second frame/);
  assert.equal(await page.locator(".ow-detail form").count(), 1);
  assert.equal(await page.locator(".os-story form,.os-story a").count(), 0);
  await fits(page);
  await page.getByRole("combobox", {name: "Version"}).selectOption("88");
  assert.equal(await page.locator(".os-story").count(), 0);
  await page.evaluate(() => work.open(104));
  assert.equal(await page.locator(".os-story").count(), 0);
  assert.deepEqual(await page.evaluate(() => fixture.actions), []);
});

function archiveItem(id, extra = {}) {
  return item(id, "brief", 0, "Record " + id, "An internal draft.", {root: id, ...extra});
}

test("older work honors filters, retries and stays put until the latest view is requested", async t => {
  const records = Array.from({length: 37}, (_, n) => archiveItem(900 + n));
  records[0].title = "Earlier target";
  const page = await view(t, 320, records, true);
  for (let n = 0; n < 4; n++) await page.getByRole("button", {name:"Show more"}).click();
  assert.equal(await page.locator(".ow-card").count(), 30);
  const load = page.getByRole("button", {name:"Load older work"});
  assert.equal(await load.isVisible(), true);
  await page.getByLabel("Find work").fill("Earlier target");
  await page.getByText("No matching work loaded").waitFor();
  await page.evaluate(() => { fixture.offline = true; });
  await load.click();
  await page.getByText(/Couldn’t load older work/).waitFor();
  await page.evaluate(() => { fixture.offline = false; });
  await load.click();
  assert.equal(await page.locator(".ow-card h3").innerText(), "Earlier target");
  assert.equal(await load.isVisible(), false);
  assert.equal(await page.evaluate(() => fixture.requests.at(-1)), "/organization/work?sector=engineering&before=907");
  await page.locator(".ow-inspect").click();
  await page.evaluate(() => work.update(fixture.staff, null, fixture.now + 90));
  await page.getByText("Back to work").click();
  assert.equal(await page.locator(".ow-card h3").innerText(), "Earlier target");
  await fits(page);
  await page.getByRole("button", {name: "Return to latest work"}).click();
  await page.getByText("No matching work loaded").waitFor();
  await page.evaluate(() => { fixture.hold = "/organization/work?sector=engineering&before=907"; });
  await load.click();
  await page.getByLabel("Team", {exact: true}).filter({visible: true}).selectOption("marketing");
  await page.evaluate(() => fixture.resume());
  await page.getByText("No saved work yet").waitFor();
  assert.equal(await page.locator(".ow-card").count(), 0);
});

test("an old linked revision and both feedback drafts survive delayed version paging", async t => {
  const versions = Array.from({length: 64}, (_, n) => archiveItem(5000 + n, {root: 5000, version: n + 1}));
  const page = await view(t, 320, versions, true);
  await page.evaluate(() => work.open(5000));
  const version = page.getByRole("combobox", {name: "Version"});
  const older = page.getByRole("button", {name: "Load older versions"});
  assert.equal(await version.inputValue(), "5000");
  assert.equal(await version.locator("option").first().innerText(), "Version 64 · Latest");
  assert.equal(await version.locator("option").count(), 30);
  await fits(page);
  const draft = page.locator("textarea");
  await draft.fill("Notes for the original");
  await page.evaluate(() => { fixture.offline = true; });
  await older.click();
  await page.getByText(/Couldn’t load older versions/).waitFor();
  assert.equal(await draft.inputValue(), "Notes for the original");
  await page.evaluate(() => {
    fixture.offline = false;
    fixture.hold = "/organization/work?history=5000&before=5035";
  });
  await older.click();
  assert.equal(await older.isDisabled(), true);
  await version.selectOption("5063");
  await draft.fill("Notes for the newest");
  await page.evaluate(() => fixture.resume());
  await page.getByText(/60 versions loaded/).waitFor();
  assert.equal(await version.inputValue(), "5063");
  assert.equal(await draft.inputValue(), "Notes for the newest");
  await older.click();
  assert.equal(await page.evaluate(() => fixture.requests.at(-1)), "/organization/work?history=5000&before=5005");
  assert.equal(await older.isVisible(), false);
  assert.deepEqual(await version.locator("option").evaluateAll(nodes => nodes.map(node => node.value)),
    versions.slice().reverse().map(row => String(row.id)));
  await version.selectOption("5000");
  assert.equal(await draft.inputValue(), "Notes for the original");
  await version.selectOption("5021");
  assert.equal(await page.locator(".ow-article h2").innerText(), "Record 5021");
  assert.equal(await draft.inputValue(), "");
  assert.deepEqual(await page.evaluate(() => fixture.actions), []);
  await fits(page);
});

test("the mobile archive shortcut jumps directly to the first older result", async t => {
  const page = await view(t, 320, Array.from({length: 67}, (_, n) => archiveItem(1000 + n)), true);
  const jump = page.getByRole("button", {name: "Jump to older work"});
  await fits(page);
  await jump.click();
  assert.equal(await page.locator(".ow-inspect:focus").getAttribute("aria-label"), "Inspect Record 1036");
  assert.equal(await page.locator(".ow-card").count(), 36);
  await jump.click();
  assert.equal(await page.locator(".ow-inspect:focus").getAttribute("aria-label"), "Inspect Record 1006");
  assert.equal(await page.locator(".ow-card").count(), 66);
  await page.getByRole("button", {name: "Show more"}).click();
  assert.equal(await page.locator(".ow-card").count(), 67);
  assert.equal(await jump.isVisible(), false);
  await fits(page);
});

test("a late history page cannot replace a different project link", async t => {
  const revisions = Array.from({length: 32}, (_, n) => archiveItem(5000 + n, {root: 5000, version: n + 1}));
  const page = await view(t, 390, [...revisions, archiveItem(6000)], true);
  await page.evaluate(() => {
    fixture.hold = "/organization/work?history=5031&before=5002";
    return work.open(5031);
  });
  await page.getByRole("button", {name: "Load older versions"}).click();
  await page.evaluate(() => work.open("6000"));
  await page.evaluate(() => fixture.resume());
  assert.equal(await page.locator(".ow-article h2").innerText(), "Record 6000");
  assert.equal(await page.getByRole("combobox", {name: "Version"}).locator("option").count(), 1);
  assert.equal(await page.getByRole("button", {name: "Load older versions"}).isVisible(), false);
});

test("Markdown downloads use the visible engineering revision and keep authored markup inert", async t => {
  const body = "Compare the two results.\n~~~\n![example](https://images.example.org/image)\n<b>literal</b>";
  const old = archiveItem(700, {title: "Earlier version", body, name: "Original Author",
    sources: [{title: "Protocol overview", url: "https://docs.example.org/protocol#section"},
      {title: "Private source", url: "https://wiki.internal/details"},
      {title: "Signed URL", url: "https://files.example.org/data?signature=private"},
      {title: "Unverified", url: "https://docs.example.org/none", verified: false}],
    source_code: "private source code", output: "private output", input_data: "private input"});
  const latest = archiveItem(701, {kind: "proposal", name: "New Author", root: 700, version: 2, body: "Updated description."});
  const page = await view(t, 320, [old, latest], true);
  await page.evaluate(() => work.open(700));
  await page.locator("textarea").fill("private feedback");
  const download = async () => {
    const event = page.waitForEvent("download");
    await page.getByRole("button", {name: "Download Markdown"}).click();
    const file = await event, chunks = [];
    for await (const chunk of await file.createReadStream()) chunks.push(chunk);
    return {name: file.suggestedFilename(), data: Buffer.concat(chunks).toString("utf8")};
  };
  const first = await download();
  assert.equal(first.name, "studio-engineering-brief-v1.md");
  assert.match(first.data, /Original Author/);
  assert.match(first.data, /Earlier version/);
  assert.match(first.data, /Version 1/);
  assert.ok(first.data.includes("~~~~text\n" + body + "\n~~~~"));
  assert.ok(first.data.includes("https://docs.example.org/protocol#section"));
  assert.match(first.data, /Protocol overview/);
  assert.match(first.data, /Internal proposal for review/);
  assert.doesNotMatch(first.data, /private|\.internal|signature|Unverified|Updated description|New Author|700/i);
  await page.getByRole("combobox", {name: "Version"}).selectOption("701");
  const second = await download();
  assert.equal(second.name, "studio-engineering-proposal-v2.md");
  assert.match(second.data, /New Author/);
  assert.match(second.data, /Updated description/);
  assert.match(second.data, /Version 2/);
  assert.doesNotMatch(second.data, /Original Author|Earlier version|Protocol overview/);
  assert.deepEqual(await page.evaluate(() => fixture.actions), []);
  assert.deepEqual(await page.evaluate(() => fixture.requests), [
    "/organization/work?sector=engineering", "/organization/work?history=700"
  ]);
  await fits(page);
});

test("no export for other teams, simulations, private details or programs", async t => {
  const items = [
    archiveItem(901, {sector: "marketing"}), archiveItem(902, {sector: "community", simulated: true}),
    archiveItem(903, {body: "Contact private@example.org"}), archiveItem(904, {kind: "program"}),
    archiveItem(905, {simulated: true}), archiveItem(906, {body: "Look under /Users/local/path"})
  ];
  const page = await view(t, 390, items, true);
  for (const item of items) {
    await page.evaluate(id => work.open(id), item.id);
    if (item.simulated) assert.match(await page.locator(".ow-article .ow-kind").textContent(), /Simulation/);
    assert.equal(await page.getByRole("button", {name: "Download Markdown"}).count(), 0);
  }
});

const latestChart = {...fixtures[0], active: true, reader: "rpc", id: 311, root: 310, version: 2};
const olderChart = {...latestChart, id: 310, version: 1};
const calculation = {
  work_id: 311, version: 2, observed_at: now, reading_at: now - 550,
  title: "Latest sample set", body: "Synthetic evidence for the replay.",
  ok: true, output: '{"values":[17,19]}',
  chart: {type: "bars", unit: "seconds", labels: ["One", "Two"], values: [17, 19]},
  sources: [{title: "Reference", url: "https://docs.example.org/current"},
    {title: "Private", url: "https://local.internal/details"}]
};

for (const width of [320, 1100]) test("a chart replay keeps the original and the evidence dates distinct at " + width, async t => {
  const page = await view(t, width, [latestChart, olderChart], true);
  const run = page.getByRole("button", {name:"Run on latest readings"});
  assert.equal(await run.count(), 0);
  await page.evaluate(data => { fixture.replay = data; return work.open(311); }, calculation);
  const original = page.locator(".ow-article > .ow-chart");
  const replay = page.locator(".ow-replay");
  const before = await original.innerHTML();
  assert.equal(await page.evaluate(() => fixture.requests.length), 2);
  await run.click();
  assert.equal(await page.evaluate(() => fixture.requests.at(-1)), "/organization/replay?work_id=311");
  assert.equal(await original.innerHTML(), before);
  assert.match(await original.locator("figcaption").innerText(), /Saved · RPC samples/);
  assert.match(await replay.locator("figcaption").innerText(), /Recalculated · RPC samples/);
  assert.match(await replay.innerText(), /Oldest of the latest public checks/);
  assert.match(await replay.innerText(), /older points from the saved history/);
  assert.match(await replay.innerText(), /Recalculated from saved readings. Original unchanged/);
  assert.deepEqual(await replay.locator("time").evaluateAll(times => times.map(t => t.dateTime)),
    [now, now - 550].map(n => new Date(n * 1000).toISOString()));
  assert.equal(await replay.locator("rect").count(), 2);
  await replay.getByText("Data table (2)").click();
  await replay.getByText("Recalculated output").click();
  assert.equal(await replay.locator("tbody tr").last().locator("td").innerText(), "19");
  assert.equal(await replay.locator("pre").innerText(), calculation.output);
  await replay.getByText("Latest evidence").click();
  assert.match(await replay.innerText(), /Latest sample set/);
  assert.match(await replay.innerText(), /Synthetic evidence/);
  assert.equal(await replay.locator("a").count(), 1);
  assert.equal(await replay.locator("a").getAttribute("href"), calculation.sources[0].url);
  await fits(page);
  await page.evaluate(() => { fixture.replay = {...fixture.replay, reading_at:null, ok:false,
    output:"No sample available", chart:null}; });
  await run.click();
  assert.match(await replay.innerText(), /Saved reading unavailable/);
  assert.match(await replay.innerText(), /Local recalculation failed/);
  assert.equal(await replay.locator("pre").innerText(), "No sample available");
  assert.equal(await replay.locator(".ow-plot").count(), 0);
  assert.equal(await original.innerHTML(), before);
  assert.deepEqual(await page.evaluate(() => fixture.actions), []);
});

test("replay is explicitly requested, text only, and limited to eligible latest work", async t => {
  const items = [olderChart, latestChart, ...[
    {simulated: true}, {active: false}, {reader: ""}, {ok: false}, {ok: null}, {reader: "library"},
    {kind: "brief"}, {sector: "marketing"}, {member_id: "retired"}
  ].map((overrides, i) => ({...latestChart, id: 410 + i, root: 410 + i, ...overrides}))];
  items.push({...fixtures[1], id: 420, root: 420, version: 1, reader: "activity", active: true});
  const page = await view(t, 390, items, true);
  const run = page.getByRole("button", {name:"Run on latest readings"});
  for (const item of items.filter(row => row.id !== 311 && row.id !== 420)) {
    await page.evaluate(id => work.open(id), item.id);
    assert.equal(await run.count(), 0);
  }
  const text = '<img src="https://example.org/img"><style>body{display:none}</style>' + "x".repeat(500);
  await page.evaluate(data => { fixture.replay = data; return work.open(420); },
    {...calculation, work_id: 420, version: 1, output: text, body: text, title: text, chart: null});
  assert.equal(await page.evaluate(() => fixture.requests.some(path => path.includes("replay"))), false);
  await run.click();
  await page.getByText("Latest evidence").click();
  assert.equal(await page.locator(".ow-replay pre").innerText(), text);
  assert.equal(await page.locator(".ow-replay img,.ow-replay style").count(), 0);
  await fits(page);
  await page.evaluate(() => { fixture.replay.version = 9; });
  await run.click();
  assert.match(await page.locator(".ow-replay").innerText(), /Recalculation unavailable/);
  assert.equal(await page.locator(".ow-replay pre").count(), 0);
});

test("delayed replay cannot cross versions or survive reopening and author retirement", async t => {
  const page = await view(t, 390, [latestChart, olderChart], true);
  const run = page.getByRole("button", {name:"Run on latest readings"});
  const version = page.getByRole("combobox", {name:"Version"});
  await page.evaluate(data => {
    fixture.hold = "/organization/replay?work_id=311";
    fixture.replay = data;
    return work.open(311);
  }, calculation);
  await run.click();
  assert.equal(await run.isDisabled(), true);
  await run.evaluate(button => button.click());
  assert.equal(await page.evaluate(() => fixture.requests.filter(url => url === fixture.hold).length), 1);
  await version.selectOption("310");
  assert.equal(await run.count(), 0);
  await version.selectOption("311");
  await page.evaluate(() => fixture.resume());
  assert.equal(await page.locator(".ow-replay-result").count(), 0);
  await run.click();
  await page.evaluate(() => work.update(fixture.staff.filter(actor => actor.id !== "keiko"), null, fixture.now + 2));
  await page.evaluate(() => fixture.resume());
  assert.equal(await run.count(), 0);
  await page.evaluate(() => work.update(fixture.staff, null, fixture.now + 3));
  assert.equal(await run.isEnabled(), true);
  assert.equal(await page.locator(".ow-replay-result").count(), 0);
  await run.click();
  await page.evaluate(() => { work.destroy(); fixture.resume(); });
  assert.equal(await page.locator(".org-work").count(), 0);
});


test("a replay conflict offers the new revision immediately while retaining the pinned draft", async t => {
  const page = await view(t, 320, [latestChart, olderChart], true);
  const run = page.getByRole("button", {name:"Run on latest readings"});
  const version = page.getByRole("combobox", {name:"Version"});
  const draft = page.locator("textarea");
  // A project links to v1. The reader deliberately selects v2 before v3 is created.
  await page.evaluate(data => { fixture.replay = data; return work.open(310); }, calculation);
  await version.selectOption("311");
  await page.locator(".ow-program summary").first().click();
  await draft.fill("Keep this note with version two.");
  await run.click();
  assert.equal(await page.locator(".ow-replay-result").count(), 1);
  await page.evaluate(() => {
    fixture.items.unshift({...fixture.items[0], id: 312, version: 3, title: "Revised chart"});
    fixture.conflict = "This work has been revised. Open the latest version.";
  });
  await run.click();
  const openLatest = page.getByRole("button", {name:"Open version 3"});
  await openLatest.waitFor();
  assert.equal(await page.evaluate(() => fixture.requests.at(-1)), "/organization/work?history=310");
  assert.equal(await run.isDisabled(), true);
  assert.equal(await page.locator(".ow-replay-result").count(), 0);
  assert.equal(await version.inputValue(), "311");
  assert.equal(await version.locator("option:checked").innerText(), "Version 2");
  assert.equal(await version.locator("option").first().innerText(), "Version 3 · Latest");
  assert.equal(await draft.inputValue(), "Keep this note with version two.");
  assert.equal(await page.locator(".ow-program details[open]").count(), 1);
  await page.evaluate(() => work.update(fixture.staff, null, fixture.now + 5));
  assert.equal(await run.isDisabled(), true);
  await fits(page);
  await openLatest.click();
  assert.equal(await version.inputValue(), "312");
  assert.equal(await draft.inputValue(), "");
  await page.evaluate(() => {
    fixture.conflict = "";
    fixture.replay = {...fixture.replay, work_id: 312, version: 3};
  });
  await run.click();
  assert.equal(await page.locator(".ow-replay-result").count(), 1);
  await version.selectOption("311");
  assert.equal(await draft.inputValue(), "Keep this note with version two.");
  assert.equal(await run.count(), 0);
  assert.deepEqual(await page.evaluate(() => fixture.requests.filter(path => path.includes("/replay"))),
    [311,311,312].map(id => "/organization/replay?work_id=" + id));
  await page.getByText("Back to work").click();
  assert.equal(await page.locator(".ow-card h3").innerText(), "Revised chart");
});

test("a 409 with missing history blocks Run, a transient conflict does not falsely supersede work", async t => {
  const page = await view(t, 390, [latestChart, olderChart], true);
  const run = page.getByRole("button", {name:"Run on latest readings"});
  const selected = page.getByRole("combobox", {name:"Version"}).locator("option:checked");
  await page.evaluate(async () => {
    await work.open(311);
    fixture.conflict = "A calculation is running. Try again shortly.";
    fixture.historyOffline = true;
  });
  await run.click();
  assert.equal(await selected.innerText(), "Version 2");
  assert.equal(await run.isDisabled(), true);
  await page.evaluate(() => { fixture.historyOffline = false; });
  await page.getByRole("button", {name:"Check versions"}).click();
  assert.equal(await selected.innerText(), "Version 2 · Latest");
  assert.equal(await run.isEnabled(), true);
  await run.click();
  assert.equal(await run.isEnabled(), true);
  assert.match(await page.locator(".ow-replay").innerText(), /still the latest version/);
  assert.equal(await page.evaluate(() => fixture.requests.filter(path => path.includes("/replay")).length), 2);
});

test("refresh notices a newer revision without a failed calculation or losing loaded history", async t => {
  const items = Array.from({length: 65}, (_, n) => ({
    ...latestChart, root: 500, id: 500 + n, version: n + 1
  }));
  const page = await view(t, 390, items, true);
  await page.evaluate(() => work.open(500));
  const version = page.getByRole("combobox", {name:"Version"});
  const older = page.getByRole("button", {name:"Load older versions"});
  await version.selectOption("564");
  await older.click();
  await page.evaluate(() => {
    fixture.items.push({...fixture.items.at(-1), id: 565, version: 66});
    return work.update(fixture.staff, null, fixture.now + 5);
  });
  assert.equal(await page.getByRole("button", {name:"Run on latest readings"}).isDisabled(), true);
  assert.equal(await version.inputValue(), "564");
  assert.equal(await version.locator("option").count(), 61);
  await older.click();
  assert.equal(await page.evaluate(() => fixture.requests.at(-1)), "/organization/work?history=500&before=506");
  assert.equal(await version.locator("option").count(), 66);
  await page.getByRole("button", {name:"Open version 66"}).click();
  assert.equal(await version.inputValue(), "565");
  assert.equal(await page.evaluate(() => fixture.requests.some(path => path.includes("/replay"))), false);
});

test("a retired author in refreshed history cannot be rerun while the roster catches up", async t => {
  const page = await view(t, 390, [latestChart, olderChart], true);
  await page.evaluate(async () => {
    await work.open(311);
    fixture.items = fixture.items.map(item => ({...item, active: false}));
    fixture.conflict = "The author or program changed. Reopen the latest version.";
  });
  const run = page.getByRole("button", {name:"Run on latest readings"});
  await run.click();
  assert.equal(await run.count(), 0);
  assert.equal(await page.getByRole("combobox", {name:"Version"}).inputValue(), "311");
});

test("a late conflict response cannot replace a different project link", async t => {
  const other = {...latestChart, id: 399, version: 1, root: 399};
  const page = await view(t, 390, [latestChart, olderChart, other], true);
  await page.evaluate(async () => {
    await work.open(311);
    fixture.conflict = "This work has been revised. Open the latest version.";
    fixture.hold = "/organization/work?history=311";
  });
  await page.getByRole("button", {name:"Run on latest readings"}).click();
  await page.getByText(/Checking for a newer revision/).waitFor();
  await page.evaluate(() => work.open(399));
  await page.evaluate(() => fixture.resume());
  const version = page.getByRole("combobox", {name:"Version"});
  assert.equal(await version.inputValue(), "399");
  assert.equal(await version.locator("option").count(), 1);
  assert.equal(await page.getByRole("button", {name:"Run on latest readings"}).isEnabled(), true);
});


test("empty teams, paging, delayed replies, offline, invalid history and teardown", async t => {
  const page = await view(t);
  await page.getByRole("button", {name: "All teams"}).click();
  await page.getByText("Show more").click();
  assert.equal(await page.locator(".ow-card").count(), 7);
  await page.getByRole("button", {name: "Developers"}).click();
  await page.getByText("No saved work yet").waitFor();
  await page.evaluate(() => { fixture.hold = "/organization/work?sector=engineering"; });
  await page.getByRole("button", {name: "Engineering"}).click();
  await page.getByRole("button", {name: "Marketing"}).click();
  await page.evaluate(() => fixture.resume());
  await page.getByText("Release notes", {exact: true}).waitFor();
  await page.evaluate(() => { fixture.offline = true; return work.update(fixture.staff, null, fixture.now + 60); });
  await page.getByText(/Couldn’t refresh/).waitFor();
  assert.equal(await page.locator(".ow-card").count(), 1);
  await page.evaluate(() => {
    fixture.offline = false;
    fixture.hold = "/organization/work?history=106";
    work.open(106);
    return work.open(105);
  });
  await page.evaluate(() => fixture.resume());
  assert.equal(await page.locator(".ow-article h2").innerText(), fixtures[1].title);
  await page.evaluate(() => work.open(9999));
  await page.getByText("Couldn’t load this version.").waitFor();
  assert.equal(await page.locator("textarea").count(), 0);
  await page.evaluate(() => { work.open(106); work.destroy(); fixture.resume(); });
  assert.equal(await page.locator(".org-work").count(), 0);
});

for (const width of [320,1200]) test("older funding plan is reviewable without a payment action at "+width,async t=>{
  const plan=item(2,"funding",0,"A paid workshop","Estimated costs only.",{root:2});
  const other=Array.from({length:42},(_,i)=>archiveItem(100+i));
  const page=await view(t,width,[plan,...other],true);
  assert.equal(await page.locator("[data-work='2']").count(),0);
  await page.getByLabel("Work type").selectOption("funding");
  const open=page.getByRole("button",{name:"Inspect A paid workshop"});
  await open.waitFor();
  assert.equal(await page.evaluate(()=>fixture.requests.at(-1)),"/organization/work?sector=engineering&kind=funding");
  await fits(page);
  await open.click();
  await page.getByText("Estimated costs only.",{exact:true}).filter({visible:true}).waitFor();
  assert.match(await page.locator(".ow-article").innerText(),/grants no spending authority/);
  assert.equal(await page.getByRole("button",{name:/^Pay|^Send funds|^Run|^Approve|^Download/}).count(),0);
  await fits(page);
  await page.getByRole("button",{name:"Back to work"}).click();
  await page.getByText("Clear filters").click();
  await page.locator(".ow-card").first().waitFor();
  assert.equal(await page.evaluate(()=>fixture.requests.at(-1)),"/organization/work?sector=engineering");
  assert.equal(await page.locator("[data-work='2']").count(),0);
  assert.deepEqual(await page.evaluate(()=>fixture.actions),[]);
});
