// node --test tests/org_stories_browser.cjs with playwright-core on NODE_PATH.
// Fresh Chromium contexts, synthetic revisions, local files only.
const {before, after, test} = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const {chromium} = require("playwright-core");
let browser;
before(async () => { browser = await chromium.launch({headless: true, executablePath: process.env.CHROME_PATH}); });
after(async () => browser?.close());

const members = [{id: "a", name: "Arden"}, {id: "b", name: "Bell"}, {id: "c", name: "Cleo"}];
const frames = [
  {caption: "“What if we tried another way?”", scene: "conversation", member_ids: ["a", "b"]},
  {caption: "The three sketches have one thing in common.", scene: "workshop", member_ids: ["c", "b", "a"]},
  {caption: "For a moment, there is only the sound of the wind.", scene: "outdoors", member_ids: []},
  {caption: "A final draft takes shape.", scene: "studio", member_ids: ["c"]}
];
const origin = "http://localhost:39846";
const files = ["/organization.css", "/org-work.css", "/org-stories.css", "/org-portraits.js", "/org-stories.js"];
async function view(t, width) {
  const page = await browser.newPage({viewport: {width, height: 1000}, serviceWorkers: "block", reducedMotion: "reduce"});
  page.setDefaultTimeout(2500);
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  t.after(async () => { await page.close(); assert.deepEqual(errors, []); });
  await page.context().route("**/*", route => {
    const url = new URL(route.request().url());
    if (url.origin === origin && route.request().method() === "GET") {
      if (url.pathname === "/") return route.fulfill({contentType: "text/html", body:
        '<!doctype html><html lang="en"><meta charset="utf-8"><title>Storyboard fixture</title>' +
        '<link rel="stylesheet" href="/organization.css"><link rel="stylesheet" href="/org-work.css">' +
        '<link rel="stylesheet" href="/org-stories.css"><main class="shell"><div class="org-work">' +
        '<article class="ow-article"><div id="frame"></div></article></div></main>' +
        '<script src="/org-portraits.js"></script><script src="/org-stories.js"></script></html>'});
      if (url.pathname === "/favicon.ico") return route.fulfill({status: 204});
      if (files.includes(url.pathname)) return route.fulfill({path: path.resolve("web", url.pathname.slice(1))});
    }
    errors.push(url.href);
    return route.abort();
  });
  await page.goto(origin);
  await page.evaluate(({members, frames}) => {
    const host = document.getElementById("frame");
    window.render = (next = frames, group = members, kind = "storyboard") =>
      window.StudioStories.render(host, {kind, story: {frames: next}}, group);
    window.viewer = render();
  }, {members, frames});
  return page;
}

for (const width of [320, 390, 1100]) test("four settings, active cast, manual steps and print at " + width, async t => {
  const page = await view(t, width);
  const next = page.getByRole("button", {name: "Next frame"});
  const back = page.getByRole("button", {name: "Previous frame"});
  assert.equal(await back.isDisabled(), true);
  for (const [i, frame] of frames.entries()) {
    const current = page.locator(".os-frame:visible");
    assert.equal(await current.count(), 1);
    assert.equal(await current.locator(".os-label strong").innerText(), "Fictional storyboard");
    assert.equal((await current.locator(".os-label span").innerText()).toLowerCase(), frame.scene);
    assert.equal(await current.locator("figcaption p").first().innerText(), frame.caption);
    assert.equal(await current.locator(".studio-portrait").count(), frame.member_ids.length);
    const names = frame.member_ids.map(id => members.find(member => member.id === id).name);
    if (names.length) assert.equal(await current.locator(".os-cast").innerText(), "Digital cast · " + names.join(" · "));
    else assert.equal(await current.locator(".os-cast").count(), 0);
    assert.equal(await current.evaluate(node => getComputedStyle(node).animationName), "none");
    assert.ok(await page.evaluate(() => [document.documentElement, document.querySelector(".os-story")]
      .every(node => node.scrollWidth <= node.clientWidth + 1)));
    if (i < frames.length - 1) await next.click();
  }
  assert.equal(await next.isDisabled(), true);
  await back.click();
  assert.match(await page.locator(".os-current").innerText(), /wind/);
  await page.emulateMedia({media: "print"});
  assert.equal(await page.locator(".os-frame:visible").count(), frames.length);
  assert.equal(await page.getByText("Fictional storyboard", {exact: true}).count(), frames.length);
  assert.equal(await page.locator(".os-frame .os-label strong:visible").count(), frames.length);
  assert.equal(await next.isVisible(), false);
  await page.emulateMedia({media: "screen"});
  assert.match(await page.locator(".os-current").innerText(), /wind/);
});

test("only supported frames render, including both length limits, and no stale art survives", async t => {
  const page = await view(t, 390);
  for (const bad of [null, [], frames.slice(0, 1), [...frames, ...frames], [frames[0], null],
    [frames[0], {...frames[1], scene: "unknown"}], [frames[0], {...frames[1], member_ids: ["a","b","c","d"]}],
    [frames[0], {...frames[1], caption: "   "}], [frames[0], {...frames[1], member_ids: [null]}]]) {
    await page.evaluate(value => { render(value); }, bad);
    assert.equal(await page.locator(".os-art").count(), 0);
    assert.match(await page.locator("#frame").innerText(), /unavailable/);
  }
  for (const list of [frames.slice(0, 2), [...frames, ...frames.slice(0, 2)]]) {
    await page.evaluate(value => { render(value); }, list);
    assert.equal(await page.locator(".os-frame").count(), list.length);
  }
  await page.evaluate(() => { render(undefined, undefined, "brief"); });
  assert.equal(await page.locator("#frame").innerText(), "");
});

test("caption is inert, unknown and duplicate members are omitted, no actions are offered", async t => {
  const page = await view(t, 320);
  const literal = '<img src="https://www.example.org/illustration"><style>p{display:none}</style>';
  await page.evaluate(({literal, frames}) => {
    const start = {scene: "conversation", caption: literal, member_ids: ["a","missing","a"]};
    window.viewer = render([start, frames[1]], [{id: "a", name: literal}]);
  }, {literal, frames});
  assert.equal(await page.locator(".os-current .studio-portrait").count(), 1);
  assert.equal(await page.locator(".os-current figcaption p").first().innerText(), literal);
  assert.equal(await page.locator(".os-current .os-cast").innerText(), "Digital cast · " + literal);
  assert.equal(await page.locator("#frame :is(a,img,style,script,form,input)").count(), 0);
  assert.equal(await page.locator("#frame button").count(), 2);
  await page.evaluate(() => viewer.update([]));
  assert.equal(await page.locator("#frame .studio-portrait").count(), 0);
  assert.equal(await page.locator("#frame .os-cast").count(), 0);
});
