// NODE_PATH=... node --test tests/org_inspector_browser.cjs. No server or live data.
// Set INSPECTOR_SCREENSHOTS to an existing directory for the two layout previews.
const { test, before, after } = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const { chromium } = require("playwright-core");
let browser;
before(async () => { browser = await chromium.launch({ headless: true, executablePath: process.env.CHROME_PATH }); });
after(async () => browser?.close());

async function fixture(t, width = 1340, selected = "protocol") {
  const page = await browser.newPage({ viewport: { width, height: 860 }, serviceWorkers: "block",
    hasTouch: width < 600, isMobile: width < 600 });
  const failures = [];
  page.setDefaultTimeout(3000);
  t.after(async () => { await page.close(); assert.deepEqual(failures, []); });
  page.on("pageerror", error => failures.push(error.message));
  await page.context().route("**/*", route => { failures.push(route.request().url()); return route.abort(); });
  await page.setContent(`<!doctype html><html lang="en"><head>
    <meta name="viewport" content="width=device-width,initial-scale=1"><style>
    :root { --ground:#0e1715;--panel:#15231f;--line:#30443d;--raised:#1c2e29;--ink:#f0f3eb;
      --muted:#acbdb6;--mint:#a5e7c4;--amber:#f3bf8d;--sans:"Helvetica Neue",system-ui,sans-serif;
      --mono:"SF Mono",Menlo,monospace;--serif:"Iowan Old Style",Georgia,serif; }
    * { box-sizing:border-box }
    body { margin:0; padding:clamp(14px,4vw,48px); background:var(--ground); font:15px/1.5 var(--sans) }
    #host { width:min(390px,100%); margin:auto }
    button,textarea,input,select { font:inherit;color:inherit }
    button { border:1px solid var(--line);padding:8px 14px }
    </style></head><body><aside id="host"></aside></body></html>`);
  await page.addStyleTag({ path: path.resolve(__dirname, "../web/org-inspector.css") });
  await page.addScriptTag({ path: path.resolve(__dirname, "../web/org-inspector.js") });
  await page.evaluate(async current => {
    const now = 1800000000;
    const member = (id, parent_id, rank, name, role, sector = "engineering") => ({
      id, parent_id, rank, name, role, sector, region: "Global", pending: 0, attention: 0, working: false, last_at: now - 180,
    });
    window.people = [
      member("coordinator", null, "coordinator", "Aster Vale", "Studio coordinator", "studio"),
      member("engineering", "coordinator", "manager", "Mica Alder", "Engineering lead"),
      { ...member("protocol", "engineering", "manager", "Flint Rowan", "Protocol education manager"), working: true, pending: 2 },
      member("pow", "protocol", "staff", "Briar Kite", "Merged mining specialist"),
      member("finality", "protocol", "staff", "Cedar Loom", "Finality explainer"),
      member("studio-team", "coordinator", "manager", "Lane Bell", "Research manager", "studio"),
    ];
    window.requests = [];
    window.inboxPosts = [];
    window.checkMail = async () => ({ inbox: mail });
    window.actions = [];
    window.selections = [];
    window.notes = [];
    window.works = [];
    window.response = id => {
      const person = people.find(p => p.id === id);
      return {
        member: { ...person, focus: "Comparing how Bitcoin and Syscoin nodes check a merged-mined block.",
          outlook: "I’m starting with a diagram before introducing the block headers.",
          interests: "Consensus rules and worked examples.", personality: "Careful and concrete.",
          turns: 7, next_at: now + 1800 },
        notes: [{ title: "Independent validation", body: "A shared mining proof still leaves each network responsible for its own validation rules.", created_at: now - 200 }],
        events: ["Reviewed a block diagram", "Asked about finality", "Updated the mining lesson", "Checked the glossary"]
          .map((title, i) => ({ id: "evt" + i, title, member_id: id, peer_id: "finality", kind: "work",
            work_id: i === 0 ? 73 : null, simulated: i === 1,
            body: "Checked a concrete example.\nA second line.", created_at: now - [180, 1140, 3600, 8000][i],
            sources: [{ title: "Source documentation", url: "https://example.invalid/docs" }] })),
      };
    };
    window.read = async id => response(id);
    window.write = async () => ({ member_id: "new-person" });
    window.mount = () => window.inspector = StudioInspector.mount(document.getElementById("host"), {
      request: (path, data) => {
        requests.push(path);
        if (path === "/organization/inbox") {
          inboxPosts.push(data);
          return checkMail();
        }
        return read(decodeURIComponent(path.split("?id=")[1]));
      },
      act: payload => { actions.push(payload); return write(payload); },
      select: id => selections.push(id), memory: id => notes.push(id), openWork: id => works.push(id),
    });
    window.refresh = (id = current) => inspector.update(people, id, now);
    mount();
    await refresh();
  }, selected);
  return page;
}

async function showDevelopment(page) {
  await page.evaluate(async () => {
    const model = "gpt-6.3-astra";
    window.progress = {
      model, next_effort: "medium", next_reason: "The next assignment is a routine review of the revised diagram.",
      milestones: [
        { title: "First diagram reviewed", detail: "A peer checked the example against the source.", at: 1799999870, work_id: 88 },
        { title: "First handoff", detail: "Asked the mining specialist to check the labels.", at: 1799990000, work_id: null },
      ],
      turns: [
        { id: 3, at: 1799999800, model, effort: "high", reason: "Two conflicting examples needed a closer look.", status: "completed" },
        { id: 2, at: 1799990000, model, effort: "low", reason: "Routine handoff.", status: "interrupted" },
        { id: 1, at: 1799980000, model: "earlier-model", effort: "medium", reason: "First outline.", status: "completed" },
      ],
    };
    window.read = id => ({ ...response(id), development: id === "protocol" ? progress : undefined });
    await refresh();
  });
}

async function showRecall(page) {
  await page.evaluate(async () => {
    window.recent = { at: 1799999800, items: [
      { id: 18, title: "Start with the diagram", kind: "core", scope: "personal", detail: "gist",
        text: "Introduce the proof visually first.", why: "Pinned preference", uses: 3 },
      { id: 9, title: "Check both networks", kind: "lesson", scope: "team", detail: "full",
        text: "Show which rules each node checks.\nCompare the diagrams side by side.", why: "Similar meaning", uses: 1 },
    ] };
    window.read = id => ({ ...response(id),
      development: id === "protocol" ? window.progress : undefined, recall: id === "protocol" ? recent : undefined });
    await refresh();
  });
}

async function showPlans(page) {
  await page.evaluate(async () => {
    window.planning = {
      agenda: [
        { id: 17, title: "Revisit the glossary", due_at: 1800086400, repeat_minutes: 1440, due: false },
        { id: 19, title: "Follow up on the diagram review", due_at: 1800003600, repeat_minutes: 0, due: false },
      ],
      traits: [
        { id: 7, kind: "habit", text: "Draw the two chains side by side.", why: "Reviewers found the split easier to follow.", at: 1799999700 },
        { id: 6, kind: "interest", text: "Visual explanations of finality", why: "A colleague asked for a concrete example.", at: 1799993600 },
      ],
      changes: [
        { action: "drop", kind: "habit", previous: "Use short labels only.", text: "", why: "The labels were ambiguous.", at: 1799999900 },
        { action: "change", kind: "habit", previous: "Show only one chain.", text: "Draw the two chains side by side.", why: "A peer requested both.", at: 1799999700 },
        { action: "add", kind: "interest", previous: "", text: "Visual explanations of finality", why: "The lesson needed examples.", at: 1799993600 },
      ],
    };
    window.read = id => ({ ...response(id), ...(id === "protocol" ?
      { ...planning, development: window.progress, recall: window.recent } : {}) });
    await refresh();
  });
}

async function showInbox(page) {
  await page.evaluate(async () => {
    window.opened = [];
    window.copies = [];
    window.open = (...args) => opened.push(args);
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: {
      writeText: async value => { copies.push(value); },
    } });
    window.mail = {
      accounts: [
        { channel: "email", state: "connected", handle: "flint@example.invalid", checked_at: 1799999900, detail: "" },
        { channel: "x", state: "setup", handle: "", checked_at: null, detail: "" },
        { channel: "reddit", state: "waiting", handle: "field_notes", checked_at: null, detail: "Awaiting a check." },
      ],
      unread: 2,
      items: [
        { id: 8, channel: "email", at: 1799999600, sender: "organizer@example.invalid", title: "Diagram review",
          text: "Can we compare both sketches on Friday?", url: "https://meet.google.com/abc-defg-hij", seen: false, redacted: false },
        { id: 6, channel: "email", at: 1799998600, sender: "withheld@example.invalid", title: "Withheld title",
          text: "Withheld message body", url: "https://meet.google.com/xyz-defg-xyz", seen: false, redacted: true },
        { id: 2, channel: "reddit", at: 1799996600, sender: "reader", title: "Reading the labels",
          text: "I found the two columns helpful.", url: "", seen: true, redacted: false },
      ],
    };
    const before = window.read;
    window.read = async id => ({ ...await before(id), inbox: id === "protocol" ? mail : undefined });
    await refresh();
  });
}

for (const width of [1340, 390]) test("member summary, activity and navigation at " + width, async t => {
  const page = await fixture(t, width);
  assert.equal(await page.textContent(".si-name"), "Flint Rowan");
  assert.equal(await page.textContent(".si-role"), "Protocol education manager");
  assert.ok(await page.isHidden(".si-contact"));
  assert.ok(await page.isHidden(".si-inbox"));
  assert.ok(await page.isHidden(".si-plans"));
  assert.ok(await page.isHidden(".si-changes"));
  assert.equal(await page.textContent(".si-approach"), "Work style and interests");
  assert.equal(await page.textContent(".si-status"), "Working");
  assert.match(await page.textContent(".si-counts"), /2 queued/);
  assert.match(await page.textContent(".si-focus"), /Bitcoin and Syscoin/);
  assert.ok(await page.isVisible(".si-outlook"));
  assert.match(await page.textContent(".si-perspective"), /diagram before/);
  assert.ok(await page.isHidden(".si-outlook .si-link"));
  assert.match(await page.textContent(".si-learning"), /validation rules/);
  assert.equal(await page.locator(".si-event:visible").count(), 3);
  assert.deepEqual(await page.evaluate(() => requests), ["/organization/member?id=protocol"]);
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  if (process.env.INSPECTOR_SCREENSHOTS) await page.screenshot({
    path: path.join(process.env.INSPECTOR_SCREENSHOTS, "inspector-" + width + ".png"), fullPage: true,
  });
  assert.match(await page.locator(".si-event-title").nth(1).textContent(), /^Simulation · /);
  await page.getByRole("button", { name: "Open work" }).click();
  assert.deepEqual(await page.evaluate(() => works), [73]);
  assert.equal(await page.locator(".si-event[open]").count(), 0);
  await page.click(".si-report button");
  await page.getByRole("button", { name: "All notes" }).click();
  await page.click(".si-style summary");
  assert.ok(await page.getByText("Careful and concrete.").isVisible());
  await page.locator(".si-event summary").first().click();
  assert.equal(await page.getAttribute(".si-event[open] a", "rel"), "noopener noreferrer");
  await page.click(".si-event[open] button");
  assert.deepEqual(await page.evaluate(() => selections), ["engineering", "finality"]);
  assert.deepEqual(await page.evaluate(() => notes), ["protocol"]);
  await page.getByRole("button", { name: "Show all 4" }).click();
  await page.evaluate(() => refresh());
  assert.equal(await page.locator(".si-event:visible").count(), 4);
  assert.ok(await page.isVisible(".si-event[open] p"));
  assert.ok(await page.isVisible(".si-traits"));
});

for (const width of [1340, 320]) test("member inbox is compact, private and read-only at " + width, async t => {
  const page = await fixture(t, width);
  await showDevelopment(page);
  await showRecall(page);
  await showPlans(page);
  const initial = (await page.locator(".si").boundingBox()).height;
  await showInbox(page);
  const closed = (await page.locator(".si").boundingBox()).height;
  assert.ok(closed - initial < 100 && closed < 1100, "collapsed inspector height " + closed);
  assert.equal(await page.textContent(".si-email"), "flint@example.invalid");
  assert.equal(await page.textContent(".si-unread"), "2 unread");
  assert.ok(await page.isHidden(".si-accounts"));
  assert.deepEqual(await page.evaluate(() => [opened, copies]), [[], []]);
  await page.getByRole("button", { name: "Copy email" }).click();
  assert.deepEqual(await page.evaluate(() => copies), ["flint@example.invalid"]);
  assert.equal(await page.textContent(".si-copied"), "Email copied.");
  await page.click(".si-inbox > summary");
  assert.deepEqual(await page.locator(".si-accounts strong").allTextContents(), ["Email", "X", "Reddit"]);
  assert.deepEqual(await page.locator(".si-connection").allTextContents(), ["Connected", "Not set up", "Waiting"]);
  assert.match(await page.innerText(".si-accounts"), /Checked /);
  assert.match(await page.innerText(".si-accounts"), /field_notes/);
  assert.match(await page.innerText(".si-notifications"), /Unread by member/);
  assert.match(await page.innerText(".si-notifications"), /Redacted notification/);
  assert.doesNotMatch(await page.locator(".si-inbox").innerHTML(), /withheld@example|Withheld title|Withheld message|xyz-defg-xyz/);
  await page.click(".si-notifications summary");
  await page.evaluate(() => refresh());
  assert.ok(await page.getByText("Seen by member", {exact:true}).isVisible());
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  assert.equal(await page.locator(".si-inbox :is(input,textarea,select,iframe,img,a)").count(), 0);
  const meet = page.getByRole("button", { name: "Open Google Meet" });
  assert.equal(await meet.count(), 1);
  await meet.evaluate(el => el.click());
  assert.deepEqual(await page.evaluate(() => opened), []);
  await meet.click();
  assert.deepEqual(await page.evaluate(() => opened), [["https://meet.google.com/abc-defg-hij", "_blank", "noopener,noreferrer"]]);
  assert.deepEqual(await page.evaluate(() => actions), []);
  assert.equal(await page.textContent(".si-unread"), "2 unread");
});

test("only exact email meeting invitations are actionable and no unreported channel is active", async t => {
  const page = await fixture(t, 320);
  await showInbox(page);
  await page.click(".si-inbox > summary");
  await page.evaluate(async () => {
    mail.accounts = [
      { channel: "email", state: "attention", handle: "", detail: "Check setup." },
      { channel: "reddit", state: "offline", handle: "reader", detail: "<em>Paused</em>", extra: "Unrelated field" },
    ];
    const valid = mail.items[0].url;
    mail.items = [valid + "?a=1", valid + "#anchor", valid + "/", valid + "\n", valid + ".invalid",
      " https://meet.google.com/abc-defg-hij", "http://meet.google.com/abc-defg-hij", "https://meet.google.com/aaa",
      "https://meet.google.com.invalid/abc-defg-hij", "https://meet.google.com/ABC-defg-hij", valid, valid]
      .map((url, i) => ({ ...mail.items[0], id:i+1, channel:i===10?"x":i===11?"reddit":"email", url,
        text:"<b>literal text</b>" + "T".repeat(130) }));
    await refresh();
  });
  assert.ok(await page.isHidden(".si-contact"));
  assert.deepEqual(await page.locator(".si-connection").allTextContents(), ["Needs attention", "Unknown", "Offline"]);
  assert.doesNotMatch(await page.textContent(".si-inbox"), /Unrelated field/);
  assert.equal(await page.locator(".si-inbox :is(b,em,a), .si-notifications button").count(), 0);
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  assert.deepEqual(await page.evaluate(() => [actions, opened, copies]), [[], [], []]);
});

test("only a redacted calendar email with a direct Meet URL keeps an explicit action", async t => {
  const page = await fixture(t, 320);
  await showInbox(page);
  await page.evaluate(async () => {
    const invite = { ...mail.items[1], calendar: true };
    mail.items = [invite, { ...invite, calendar: false }, { ...invite, calendar: "yes" },
      { ...invite, redacted: undefined }, { ...invite, channel: "x" }, { ...invite, channel: "reddit" },
      { ...invite, url: invite.url + "?authuser=1" }, { ...invite, url: invite.url + "#abc" },
      { ...invite, url: invite.url + "/" }, { ...invite, url: "https://example.invalid/abc-defg-hij" }]
      .map((item, index) => ({ ...item, id: index + 1 }));
    await refresh();
  });
  await page.click(".si-inbox > summary");
  const feed = page.locator(".si-notifications");
  assert.equal(await feed.getByText("Google Meet invitation", {exact:true}).count(), 1);
  assert.doesNotMatch(await feed.innerHTML(), /withheld@example|Withheld title|Withheld message|authuser|#abc|example.invalid/);
  assert.equal(await feed.locator("button").count(), 1);
  assert.deepEqual(await page.evaluate(() => [inboxPosts, opened, actions]), [[], [], []]);
  await page.getByRole("button", {name:"Open Google Meet"}).click();
  assert.deepEqual(await page.evaluate(() => opened), [["https://meet.google.com/xyz-defg-xyz", "_blank", "noopener,noreferrer"]]);
});

test("checking email is explicit, posts only the selected ID and refreshes that member without losing drafts", async t => {
  const page = await fixture(t, 320);
  await showInbox(page);
  await page.click(".si-message");
  await page.fill("textarea", "Keep my unsent message");
  await page.click(".si-inbox > summary");
  await page.click(".si-notifications summary");
  const check = page.getByRole("button", {name:"Check inbox"});
  await page.evaluate(() => {
    requests.length = 0;
    window.checkMail = () => new Promise(resolve => { window.finishCheck = resolve; });
  });
  await check.evaluate(button => button.click());
  assert.deepEqual(await page.evaluate(() => requests), []);
  await check.click();
  assert.ok(await check.isDisabled());
  assert.deepEqual(await page.evaluate(() => inboxPosts), [{member_id:"protocol"}]);
  assert.deepEqual(await page.evaluate(() => requests), ["/organization/inbox"]);
  await page.evaluate(() => {
    mail.items.unshift({...mail.items[0], id:11, title:"New reply"});
    mail.unread = 3;
    finishCheck({inbox:mail});
  });
  await page.getByText("Inbox checked.", {exact:true}).waitFor();
  assert.deepEqual(await page.evaluate(() => requests), ["/organization/inbox", "/organization/member?id=protocol"]);
  assert.equal(await page.textContent(".si-unread"), "3 unread");
  assert.ok(await page.isVisible(".si-notifications details[open]"));
  assert.ok(await page.getByText("New reply").isVisible());
  assert.equal(await page.inputValue("textarea"), "Keep my unsent message");
  assert.ok(await check.isEnabled());
  assert.deepEqual(await page.evaluate(() => [actions, opened, selections]), [[], [], []]);
});

test("manual checks require a linked email state and suppress provider errors", async t => {
  const page = await fixture(t);
  await showInbox(page);
  await page.click(".si-inbox > summary");
  const check = page.getByRole("button", {name:"Check inbox"});
  for (const state of ["setup", "waiting", "unknown", "attention", "offline", "connected"]) {
    await page.evaluate(async value => {
      mail.accounts[0].state = value;
      mail.accounts[1].state = "connected";
      await refresh();
    }, state);
    assert.equal(await check.isVisible(), ["attention", "offline", "connected"].includes(state));
  }
  await page.evaluate(() => {
    window.checkMail = async () => { throw Error("Private provider response"); };
  });
  await check.click();
  await page.getByText(/Couldn’t confirm the check/).waitFor();
  assert.doesNotMatch(await page.textContent(".si"), /Private provider response/);
  assert.ok(await check.isEnabled());
  assert.deepEqual(await page.evaluate(() => inboxPosts), [{member_id:"protocol"}]);
  assert.deepEqual(await page.evaluate(() => actions), []);
});

test("a late manual response cannot reopen or refresh a different member's inbox", async t => {
  const page = await fixture(t);
  await showInbox(page);
  await page.click(".si-inbox > summary");
  await page.evaluate(() => {
    requests.length = 0;
    window.checkMail = () => new Promise(resolve => { window.finishCheck = resolve; });
  });
  await page.getByRole("button", {name:"Check inbox"}).click();
  await page.evaluate(async () => { await refresh("pow"); finishCheck({inbox:mail}); });
  assert.deepEqual(await page.evaluate(() => requests), ["/organization/inbox", "/organization/member?id=pow"]);
  assert.ok(await page.isHidden(".si-inbox"));
  assert.doesNotMatch(await page.textContent(".si"), /Diagram review|organizer@example|Inbox checked/);
});

test("copy failure keeps the address selectable and switching away clears pending copy feedback", async t => {
  const page = await fixture(t, 320);
  await showInbox(page);
  await page.evaluate(async () => {
    mail.accounts[0].handle = "M".repeat(60) + "@example.invalid";
    navigator.clipboard.writeText = async () => { throw Error("Not available"); };
    delete mail.items[0].redacted;
    await refresh();
  });
  await page.click(".si-contact button");
  assert.match(await page.textContent(".si-copied"), /Select the address/);
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  assert.doesNotMatch(await page.textContent(".si-inbox"), /organizer@example|Diagram review/);
  await page.evaluate(() => {
    navigator.clipboard.writeText = () => new Promise(resolve => { window.finishCopy = resolve; });
  });
  await page.click(".si-contact button");
  assert.ok(await page.isDisabled(".si-contact button"));
  await page.evaluate(async () => {
    people.find(person => person.id === "protocol").active = false;
    await refresh();
    finishCopy();
  });
  assert.equal(await page.locator(".si-inbox").count(), 0);
  assert.doesNotMatch(await page.textContent(".si"), /Email copied|@example|Select the address/);
  assert.deepEqual(await page.evaluate(() => [actions, opened]), [[], []]);
});

test("member switch, inactive status, failure and logout clear the inbox including retained DOM", async t => {
  const page = await fixture(t);
  await showInbox(page);
  await page.click(".si-inbox > summary");
  await page.evaluate(async () => {
    window.old = document.querySelector(".si-inbox");
    window.oldContact = document.querySelector(".si-contact");
    const before = window.read;
    let done;
    window.read = id => new Promise(resolve => { done = () => resolve(before(id)); });
    const slow = refresh();
    window.read = before;
    await refresh("pow");
    done();
    await slow;
  });
  assert.ok(await page.isHidden(".si-inbox"));
  assert.doesNotMatch(await page.evaluate(() => old.textContent + oldContact.textContent + document.body.textContent),
    /organizer@example|flint@example|Diagram review/);
  await page.evaluate(async () => {
    const before = window.read;
    window.read = async id => {
      const data = await before(id);
      data.member.active = 0;
      return data;
    };
    await refresh();
    window.read = before;
  });
  assert.ok(await page.isHidden(".si-inbox"));
  await page.evaluate(() => refresh());
  assert.ok(await page.isVisible(".si-contact"));
  await page.evaluate(async () => {
    const before = window.read;
    window.read = async () => { throw Error("Unavailable"); };
    await refresh();
    window.read = before;
  });
  assert.ok(await page.isHidden(".si-inbox"));
  assert.doesNotMatch(await page.textContent(".si"), /flint@example|Diagram review/);
  await page.evaluate(async () => {
    await refresh();
    window.removed = document.querySelector(".si");
    inspector.destroy();
  });
  assert.doesNotMatch(await page.evaluate(() => removed.textContent), /flint@example|Diagram review/);
  assert.deepEqual(await page.evaluate(() => [actions, opened, copies]), [[], [], []]);
});

for (const width of [1340, 320]) test("plans show local check-ins, cadence and due status without taking action at " + width, async t => {
  const page = await fixture(t, width);
  await showDevelopment(page);
  await showRecall(page);
  await showPlans(page);
  const plans = page.locator(".si-plans"), entries = plans.locator("li");
  assert.match(await plans.locator("summary").innerText(), /Next · /);
  assert.equal(await entries.first().isVisible(), false);
  await plans.locator("summary").click();
  assert.match(await entries.first().innerText(), /Follow up on the diagram review/);
  assert.match(await entries.first().innerText(), /One time/);
  assert.match(await entries.last().innerText(), /Daily/);
  const stamp = entries.first().locator("time");
  assert.equal(await stamp.getAttribute("datetime"), new Date(1800003600000).toISOString());
  assert.equal(await stamp.innerText(), await page.evaluate(() => new Date(1800003600000).toLocaleString(undefined,
    { month: "short", day: "numeric", hour: "numeric", minute: "2-digit", timeZoneName: "short" })));
  await page.evaluate(async () => {
    planning.agenda.push({ id: 20, title: "Check the example", due_at: 1799999900, repeat_minutes: 120, due: true },
      { id: 21, title: "Check the replies", due_at: 1799999950, repeat_minutes: 90 });
    await refresh();
  });
  assert.match(await plans.locator("summary").innerText(), /2 due/);
  assert.match(await entries.first().innerText(), /Every 2 hours/);
  assert.match(await entries.nth(1).innerText(), /Every 90 minutes/);
  assert.equal(await plans.locator(".si-due").count(), 2);
  assert.ok(await page.isVisible(".si-reasoning > summary"));
  assert.ok(await page.isVisible(".si-recall > summary"));
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await page.evaluate(async () => { planning.agenda = []; await refresh(); });
  assert.ok(await plans.isHidden());
  assert.equal(await entries.count(), 0);
  assert.deepEqual(await page.evaluate(() => actions), []);
});

test("a future-year reminder includes its year and a stopped reader has no false check-in", async t => {
  const page = await fixture(t, 320);
  await showPlans(page);
  await page.evaluate(async () => {
    planning.agenda = [{ id: 1, title: "Revisit next year", due_at: 1831536000, repeat_minutes: 10080 }];
    await refresh();
  });
  await page.click(".si-plans summary");
  assert.match(await page.innerText(".si-next"), /2028/);
  assert.match(await page.innerText(".si-schedule"), /2028.*Weekly/);
  await page.evaluate(async () => {
    window.read = id => {
      const data = response(id);
      data.member.next_at = 253402300799;
      return data;
    };
    await refresh();
  });
  assert.ok(await page.isHidden(".si-plans"));
  await page.click(".si-style > summary");
  assert.match(await page.innerText(".si-traits"), /No scheduled turn/);
});

test("current habits, interests and recent changes keep separate histories and clear on selection or error", async t => {
  const page = await fixture(t, 320);
  await showPlans(page);
  await page.click(".si-style > summary");
  assert.equal(await page.textContent(".si-habits"), "1 habit · 1 interest");
  assert.match(await page.innerText(".si-traits"), /Starting approach/);
  assert.match(await page.innerText(".si-traits"), /Careful and concrete/);
  assert.match(await page.innerText(".si-traits"), /Reviewers found the split easier/);
  assert.doesNotMatch(await page.innerText(".si-traits"), /Use short labels/);
  assert.equal(await page.locator(".si-revisions li:visible").count(), 0);
  await page.click(".si-changes summary");
  const rows = page.locator(".si-revisions li");
  assert.equal(await rows.count(), 3);
  assert.match(await rows.first().innerText(), /Dropped a habit/);
  assert.match(await rows.first().innerText(), /Use short labels only/);
  assert.match(await rows.nth(1).innerText(), /Previously · Show only one chain/);
  assert.match(await rows.last().innerText(), /Added an interest/);
  await page.evaluate(async () => {
    planning.traits[0].text = "<em>literal</em>" + "T".repeat(150);
    await refresh();
  });
  assert.equal(await page.locator(".si-traits em").count(), 0);
  assert.ok(await page.isVisible(".si-revisions"));
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await page.evaluate(() => refresh("pow"));
  assert.ok(await page.isHidden(".si-plans"));
  assert.equal(await rows.count(), 0);
  assert.doesNotMatch(await page.textContent(".si-style"), /literal|split easier/);
  await page.evaluate(async () => {
    await refresh();
    window.read = async () => { throw Error("Unavailable"); };
    await refresh();
  });
  assert.ok(await page.isHidden(".si-plans"));
  assert.ok(await page.isHidden(".si-style"));
  assert.doesNotMatch(await page.textContent(".si"), /literal|Follow up on the diagram review/);
  assert.deepEqual(await page.evaluate(() => actions), []);
});

test("last recall is a single opt-in disclosure with exact text, scope, basis and member recall count", async t => {
  const page = await fixture(t, 320);
  const panel = page.locator(".si-recall");
  assert.ok(await panel.isHidden());
  await showDevelopment(page);
  await showRecall(page);
  assert.ok(await panel.isVisible());
  assert.equal(await panel.locator("summary").count(), 1);
  assert.equal(await panel.locator("li:visible").count(), 0);
  await panel.locator("summary").click();
  assert.ok(await page.isVisible(".si-reasoning > summary"));
  assert.ok(await page.isHidden(".si-forecast"));
  assert.match(await panel.locator(".si-when").textContent(), /Last completed turn · /);
  const rows = panel.locator("li");
  assert.equal(await rows.count(), 2);
  assert.match(await rows.first().innerText(), /Personal · Pinned preference · Gist/);
  assert.match(await rows.first().innerText(), /3 recalls/);
  assert.match(await rows.last().innerText(), /Team · Lesson · Full text/);
  assert.match(await rows.last().innerText(), /Similar meaning · 1 recall$/);
  assert.deepEqual(await rows.locator("p").allTextContents(), await page.evaluate(() => recent.items.map(item => item.text)));
  await page.evaluate(() => refresh());
  assert.ok(await rows.first().isVisible());
  await page.evaluate(async () => {
    recent.items = [{...recent.items[0], kind: "outlook", scope: "shared", text: "<em>literal</em>" + "W".repeat(500)}];
    await refresh();
  });
  assert.equal(await rows.count(), 1);
  assert.match(await rows.first().innerText(), /Everyone · Outlook · Gist/);
  assert.equal(await rows.locator("em").count(), 0);
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await page.evaluate(() => refresh("pow"));
  assert.ok(await panel.isHidden());
  assert.equal(await rows.count(), 0);
  await page.evaluate(() => refresh());
  assert.ok(await rows.first().isHidden());
  assert.deepEqual(await page.evaluate(() => actions), []);
});

test("withdrawn or unavailable recall clears the disclosure and cannot reopen automatically", async t => {
  const page = await fixture(t);
  await showRecall(page);
  await page.click(".si-recall summary");
  await page.evaluate(async () => {
    recent.items = [];
    await refresh();
  });
  assert.ok(await page.isHidden(".si-recall"));
  assert.doesNotMatch(await page.textContent(".si"), /Introduce the proof/);
  await showRecall(page);
  assert.equal(await page.locator(".si-recall[open]").count(), 0);
  await page.click(".si-recall summary");
  await page.evaluate(async () => {
    window.read = () => { throw Error("Unavailable"); };
    await refresh();
  });
  assert.ok(await page.isHidden(".si-recall"));
  assert.equal(await page.locator(".si-recall li").count(), 0);
});

for (const width of [1340, 320]) test("reasoning separates estimates, recorded turns and earned milestones at " + width, async t => {
  const page = await fixture(t, width);
  assert.ok(await page.isHidden(".si-reasoning"));
  await showDevelopment(page);
  assert.equal(await page.textContent(".si-estimate"), "Next estimate · Medium");
  assert.ok(await page.isHidden(".si-forecast"));
  await page.click(".si-reasoning > summary");
  assert.equal(await page.textContent(".si-model"), "GPT-6.3 Astra");
  assert.match(await page.textContent(".si-criteria"), /routine review/);
  const recorded = page.locator(".si-history").first();
  assert.equal(await recorded.locator("li:visible").count(), 2);
  assert.equal(await recorded.locator("strong").first().textContent(), "High · Completed");
  assert.match(await recorded.locator("li").first().textContent(), /conflicting examples/);
  assert.equal(await recorded.locator("strong").nth(1).textContent(), "Low · Interrupted");
  assert.equal(await recorded.locator("time:visible").count(), 2);
  await recorded.locator(".si-earlier summary").click();
  assert.ok(await recorded.getByText("earlier-model").isVisible());
  const work = page.locator(".si-history .si-link");
  assert.equal(await work.count(), 1);
  await work.focus();
  await page.evaluate(async () => {
    progress.next_effort = "high";
    progress.next_reason = "The assignment changed.";
    await refresh();
  });
  assert.ok(await page.isVisible(".si-earlier[open] li"));
  assert.equal(await page.textContent(".si-estimate"), "Next estimate · High");
  assert.equal(await page.textContent(".si-criteria"), "The assignment changed.");
  assert.ok(await work.evaluate(button => button === document.activeElement));
  await work.click();
  assert.deepEqual(await page.evaluate(() => works), [88]);
  assert.deepEqual(await page.evaluate(() => actions), []);
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await page.evaluate(() => refresh("pow"));
  assert.ok(await page.isHidden(".si-reasoning"));
  assert.equal(await page.locator(".si-history .si-link").count(), 0);
  assert.ok(await page.isVisible(".si-focus"));
});

test("reasoning never invents past effort and drops stale milestones and unsupported fields", async t => {
  const page = await fixture(t, 390);
  await showDevelopment(page);
  await page.click(".si-reasoning > summary");
  await page.evaluate(async () => {
    const old = document.querySelector(".si-history .si-link");
    progress.turns = [];
    progress.milestones = [];
    progress.next_reason = "Review <em>source</em> first.";
    progress.extra = "Not part of the criteria";
    await refresh();
    old.click();
  });
  assert.deepEqual(await page.evaluate(() => works), []);
  assert.equal(await page.textContent(".si-criteria"), "Review <em>source</em> first.");
  assert.equal(await page.locator(".si-reasoning em").count(), 0);
  assert.doesNotMatch(await page.textContent(".si-reasoning"), /Not part|First diagram|High ·/);
  assert.ok(await page.getByText("No recorded effort yet.").isVisible());
  assert.ok(await page.getByText("Milestones", { exact: true }).isHidden());
  await page.evaluate(async () => {
    window.read = () => { throw Error("Unavailable"); };
    await refresh();
  });
  assert.ok(await page.isHidden(".si-reasoning"));
  assert.equal(await page.textContent(".si-criteria"), "");
});

test("an expanded outlook follows the latest poll, clears on errors and never carries across members", async t => {
  const page = await fixture(t, 390);
  const long = "An example makes the distinction clearer. ".repeat(9) + "I’ll keep drawing diagrams.";
  await page.evaluate(async value => {
    window.read = id => {
      const data = response(id);
      data.member.outlook = id === "protocol" ? value : "";
      return data;
    };
    await refresh();
  }, long);
  assert.match(await page.textContent(".si-perspective"), /…$/);
  await page.getByRole("button", { name: "Read full outlook" }).click();
  assert.equal(await page.textContent(".si-perspective"), long);
  await page.evaluate(() => refresh());
  assert.equal(await page.textContent(".si-perspective"), long);
  await page.getByRole("button", { name: "Show less" }).click();
  assert.match(await page.textContent(".si-perspective"), /…$/);
  await page.evaluate(() => refresh("pow"));
  assert.ok(await page.isHidden(".si-outlook"));
  await page.evaluate(async () => {
    await refresh();
    window.read = async () => { throw Error("Unavailable"); };
    await refresh();
  });
  assert.ok(await page.isHidden(".si-outlook"));
  assert.equal(await page.textContent(".si-perspective"), "");
});

test("work links follow refreshed events without stale targets or lost drafts", async t => {
  const page = await fixture(t, 390);
  await page.click(".si-message");
  await page.fill("textarea", "Keep while reading");
  await page.locator(".si-event summary").first().click();
  await page.evaluate(async () => {
    const prior = document.querySelector(".si-work");
    window.read = id => {
      const data = response(id);
      data.events.forEach((event, i) => event.work_id = [99, 0, -1, "8"][i]);
      return data;
    };
    await refresh();
    prior.click();
  });
  assert.ok(await page.isVisible(".si-event[open] p"));
  assert.equal(await page.locator(".si-work").count(), 1);
  await page.click(".si-work");
  assert.deepEqual(await page.evaluate(() => works), [99]);
  assert.equal(await page.inputValue("textarea"), "Keep while reading");
  assert.deepEqual(await page.evaluate(() => actions), []);
});

test("keyboard navigation returns to the right trigger and opens work without expanding activity", async t => {
  const page = await fixture(t);
  await page.click(".si-manage");
  await page.keyboard.press("Enter");
  await page.click(".si-close");
  assert.ok(await page.evaluate(() => document.activeElement.matches(".si-manage")));
  await page.locator(".si-event summary").first().focus();
  await page.keyboard.press("Tab");
  await page.evaluate(() => refresh());
  assert.equal(await page.getAttribute(".si-work:focus", "aria-description"), "Reviewed a block diagram");
  await page.keyboard.press("Enter");
  assert.deepEqual(await page.evaluate(() => works), [73]);
  assert.equal(await page.locator(".si-event[open]").count(), 0);
});

test("a phone tap brings the editor into view and polling leaves the reading position alone", async t => {
  const page = await fixture(t, 320);
  await page.setViewportSize({ width: 320, height: 565 });
  await page.evaluate(() => {
    document.querySelector("#host").style.marginTop = "650px";
    document.querySelector(".si-message").scrollIntoView({ block: "end" });
  });
  await page.tap(".si-message");
  assert.ok(await page.evaluate(() => {
    const rect = document.querySelector(".si-tray").getBoundingClientRect();
    return rect.top >= 0 && rect.bottom <= innerHeight + 1 && document.activeElement.matches("textarea");
  }));
  await page.fill("textarea", "Keep my place.");
  const scroll = await page.evaluate(() => scrollY);
  await page.evaluate(() => refresh());
  assert.equal(await page.evaluate(() => scrollY), scroll);
  assert.equal(await page.inputValue("textarea"), "Keep my place.");
  assert.ok(await page.evaluate(() => {
    const summary = document.querySelector(".si-entry summary").getBoundingClientRect();
    const work = document.querySelector(".si-work").getBoundingClientRect();
    return summary.right < work.left && work.right <= innerWidth && document.documentElement.scrollWidth <= innerWidth;
  }));
});

test("private drafts survive polling and selection without crossing member IDs", async t => {
  const page = await fixture(t);
  await page.click(".si-message");
  await page.fill("textarea", "A question for Flint");
  await page.evaluate(async () => {
    document.querySelector("textarea").setSelectionRange(4, 7);
    people[2].pending++;
    await refresh();
  });
  assert.ok(await page.evaluate(() => document.activeElement === document.querySelector("textarea")));
  assert.equal(await page.locator("textarea").evaluate(el => el.selectionStart), 4);
  assert.match(await page.textContent(".si-counts"), /3 queued/);
  await page.evaluate(() => refresh("pow"));
  assert.ok(!await page.locator(".si").evaluate(el => el.textContent.includes("A question for Flint")));
  assert.ok(await page.isVisible(".si-other"));
  await page.click(".si-message");
  assert.equal(await page.inputValue("textarea"), "");
  await page.fill("textarea", "   ");
  assert.ok(await page.isDisabled(".si-submit"));
  await page.fill("textarea", "Z".repeat(1201));
  assert.ok(await page.isDisabled(".si-submit"));
  await page.fill("textarea", "  A separate instruction.  ");
  await page.click(".si-submit");
  await page.evaluate(() => refresh());
  assert.equal(await page.inputValue("textarea"), "A question for Flint");
  assert.equal(await page.evaluate(() => window.dispatchEvent(new Event("beforeunload", { cancelable: true }))), false);
  await page.click(".si-submit");
  assert.deepEqual(await page.evaluate(() => actions), [
    { action: "message", member_id: "pow", body: "A separate instruction." },
    { action: "message", member_id: "protocol", body: "A question for Flint" },
  ]);
});

test("review is directed to the manager, and failures preserve the private draft", async t => {
  const page = await fixture(t, 390, "finality");
  await page.click(".si-manage");
  assert.equal(await page.locator('[data-action="add"]').count(), 0);
  await page.click('[data-action="review"]');
  assert.match(await page.textContent(".si-form"), /Flint Rowan/);
  await page.fill("textarea", "Please review the timeline.");
  await page.evaluate(() => { window.write = async () => { throw Error("Please refresh the team."); }; });
  await page.click(".si-submit");
  assert.equal(await page.inputValue("textarea"), "Please review the timeline.");
  assert.equal(await page.textContent(".si-notice"), "Please refresh the team.");
  assert.deepEqual(await page.evaluate(() => actions), [
    { action: "review", member_id: "finality", body: "Please review the timeline." },
  ]);
});

for (const id of ["coordinator", "engineering"]) test("a " + id + " can add a direct report", async t => {
  const page = await fixture(t, 390, id);
  await page.click(".si-manage");
  if (id !== "coordinator") await page.click('[data-action="add"]');
  else assert.equal(await page.locator('[data-action="retire"], [data-action="review"]').count(), 0);
  await page.selectOption("select", "manager");
  await page.fill('[name="name"]', "Q".repeat(61));
  assert.ok(await page.isDisabled(".si-submit"));
  await page.fill('[name="name"]', "Fern Glass");
  await page.fill('[name="role"]', "Wallet manager");
  await page.fill('[name="region"]', "Global");
  await page.click(".si-submit");
  assert.deepEqual(await page.evaluate(() => actions), [
    { action: "add", member_id: id, rank: "manager", name: "Fern Glass", role: "Wallet manager", region: "Global" },
  ]);
  assert.deepEqual(await page.evaluate(() => selections), ["new-person"]);
});

for (const [id, force, replace] of [
  ["engineering", true, true], ["protocol", false, false], ["studio-team", false, false], ["pow", false, true],
]) test("retirement needs a reason and separate confirmation for " + id, async t => {
  const page = await fixture(t, 334, id);
  await page.click(".si-manage");
  await page.click('[data-action="retire"]');
  assert.equal(await page.locator('input[name="replace"]').count(), force ? 0 : 1);
  if (!force && replace) await page.check('[name="replace"]');
  assert.ok(await page.isDisabled(".si-submit"));
  await page.fill("textarea", "A".repeat(251));
  assert.ok(await page.isDisabled(".si-submit"));
  await page.fill("textarea", "The assignment changed.");
  await page.click(".si-submit");
  assert.deepEqual(await page.evaluate(() => actions), []);
  const name = await page.textContent(".si-name");
  assert.ok((await page.textContent(".si-confirm")).includes(name));
  await page.click(".si-confirm .si-discard");
  assert.equal(await page.inputValue("textarea"), "The assignment changed.");
  await page.click(".si-submit");
  await page.evaluate(() => refresh());
  await page.click(".si-danger");
  assert.deepEqual(await page.evaluate(() => actions), [
    { action: "retire", member_id: id, body: "The assignment changed.", replace },
  ]);
  assert.ok(await page.isDisabled(".si-manage"));
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
});

test("changing the reporting line withdraws confirmation and keeps the reason", async t => {
  const page = await fixture(t);
  await page.click(".si-manage");
  await page.click('[data-action="retire"]');
  await page.fill("textarea", "A reason for an owner decision.");
  await page.click(".si-submit");
  await page.evaluate(async () => {
    people.find(p => p.id === "finality").parent_id = "engineering";
    await refresh();
  });
  assert.ok(await page.isHidden(".si-danger"));
  assert.equal(await page.inputValue("textarea"), "A reason for an owner decision.");
  assert.deepEqual(await page.evaluate(() => actions), []);
});

test("late and mismatched reads cannot replace the selected member's details", async t => {
  const page = await fixture(t);
  await page.evaluate(async () => {
    let done;
    window.read = () => new Promise(resolve => { done = resolve; });
    const slow = refresh("pow");
    window.read = async id => response(id);
    await refresh("protocol");
    done({ ...response("pow"), notes: [{ body: "Stale note" }] });
    await slow;
  });
  assert.equal(await page.textContent(".si-name"), "Flint Rowan");
  assert.ok(!await page.locator(".si").evaluate(el => el.textContent.includes("Stale note")));
  await page.evaluate(async () => {
    window.read = async () => response("pow");
    await refresh();
  });
  assert.ok(await page.isVisible(".si-issue"));
  assert.equal(await page.locator(".si-event").count(), 0);
  await page.evaluate(() => { window.read = async id => response(id); });
  await page.click(".si-issue button");
  assert.ok(await page.isHidden(".si-issue"));
  assert.equal(await page.locator(".si-event:visible").count(), 3);
});

test("a slow save cannot switch away from a new selection or run twice", async t => {
  const page = await fixture(t);
  await page.click(".si-manage");
  await page.click('[data-action="add"]');
  await page.evaluate(async () => {
    window.write = () => new Promise(resolve => { window.done = resolve; });
    const form = document.querySelector("form");
    form.requestSubmit();
    form.requestSubmit();
    await refresh("finality");
    done({ member_id: "new-person" });
  });
  assert.equal(await page.textContent(".si-name"), "Cedar Loom");
  assert.deepEqual(await page.evaluate(() => selections), []);
  assert.deepEqual(await page.evaluate(() => actions), [
    { action: "add", member_id: "protocol", rank: "staff", name: "", role: "", region: "" },
  ]);
  assert.ok(!await page.locator(".si-notice").textContent());
});

test("sources are HTTPS links only, event text stays plain, very long text fits", async t => {
  const page = await fixture(t, 334);
  await page.evaluate(async () => {
    people[2].name = "N".repeat(60);
    people[2].role = "R".repeat(100);
    window.read = async id => {
      const data = response(id), event = data.events[0];
      event.title = "Important <em>update</em>";
      event.body = "Q".repeat(1200);
      event.sources.push({ url: "javascript:void(0)" }, { url: "/internal" }, { url: "http://example.invalid" });
      return data;
    };
    await refresh();
  });
  await page.locator(".si-event summary").first().click();
  assert.equal(await page.locator(".si em").count(), 0);
  assert.equal(await page.locator(".si-event[open] a").count(), 1);
  assert.equal(await page.getAttribute(".si-event[open] a", "href"), "https://example.invalid/docs");
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
});

test("teardown cancels late work, detaches draft protection and starts empty on remount", async t => {
  const page = await fixture(t);
  await page.click(".si-message");
  await page.fill("textarea", "This draft is private.");
  await page.evaluate(async () => {
    let done;
    window.read = () => new Promise(resolve => { done = resolve; });
    const late = refresh();
    inspector.destroy();
    done(response("protocol"));
    await late;
  });
  assert.equal(await page.locator("#host").textContent(), "");
  assert.ok(await page.evaluate(() => window.dispatchEvent(new Event("beforeunload", { cancelable: true }))));
  await page.evaluate(async () => {
    window.read = async id => response(id);
    mount();
    await refresh("missing");
  });
  assert.equal(await page.locator(".si button").count(), 0);
  await page.evaluate(() => refresh());
  await page.click(".si-message");
  assert.equal(await page.inputValue("textarea"), "");
});

test("a departed recipient's text is recoverable locally and cannot be submitted to their successor", async t => {
  const page = await fixture(t, 390);
  await page.click(".si-message");
  await page.fill("textarea", "A draft for the previous member.");
  await page.evaluate(async () => {
    people = people.filter(person => person.id !== "protocol");
    await refresh("engineering");
  });
  await page.click(".si-orphan summary");
  const copy = page.locator(".si-orphan textarea[readonly]");
  await copy.waitFor();
  assert.equal(await copy.inputValue(), "A draft for the previous member.");
  await page.click(".si-message");
  assert.equal(await page.inputValue(".si-form textarea"), "");
  page.once("dialog", dialog => dialog.accept());
  await page.click(".si-orphan .si-discard");
  assert.ok(await page.isHidden(".si-other"));
  assert.deepEqual(await page.evaluate(() => actions), []);
  assert.ok(await page.evaluate(() => window.dispatchEvent(new Event("beforeunload", { cancelable: true }))));
});

test("a newer poll wins if an earlier request finishes last", async t => {
  const page = await fixture(t);
  await page.evaluate(async () => {
    let resolve;
    window.read = () => new Promise(done => { resolve = done; });
    const earlier = refresh();
    const fresh = response("protocol");
    fresh.member.focus = "The latest task";
    window.read = async () => fresh;
    await refresh();
    resolve(response("protocol"));
    await earlier;
  });
  assert.equal(await page.textContent(".si-focus"), "The latest task");
});

test("reaching report capacity preserves existing fields without allowing another add", async t => {
  const page = await fixture(t);
  await page.click(".si-manage");
  await page.click('[data-action="add"]');
  await page.fill('[name="name"]', "New editor");
  await page.evaluate(async () => {
    const staff = people.find(p => p.id === "pow");
    for (let i = 0; i < 14; i++) people.push({ ...staff, id: "specialist-" + i });
    await refresh();
  });
  assert.ok(await page.isDisabled(".si-submit"));
  assert.equal(await page.inputValue('[name="name"]'), "New editor");
  assert.deepEqual(await page.evaluate(() => actions), []);
});
