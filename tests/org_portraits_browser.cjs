// Offline only. Run with node --test tests/org_portraits_browser.cjs and playwright-core.
const { test, before, after } = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const { chromium } = require("playwright-core");

let browser;
before(async () => { browser = await chromium.launch({executablePath: process.env.CHROME_PATH}); });
after(async () => browser?.close());

async function fixture(t) {
  const page = await browser.newPage({serviceWorkers: "block"});
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  page.on("console", msg => { if (msg.type() === "error") errors.push(msg.text()); });
  t.after(async () => { await page.close(); assert.deepEqual(errors, []); });
  const origin = "http://localhost:39845";
  await page.context().route("**/*", route => {
    const url = route.request().url();
    if (url === origin + "/") return route.fulfill({
      contentType:"text/html", headers:{"Content-Security-Policy":"default-src 'none'; script-src 'self'; style-src 'self'"},
      body:'<!doctype html><meta charset="utf-8"><link rel="stylesheet" href="/org-inspector.css">' +
        '<script src="/org-portraits.js"></script><script src="/org-inspector.js"></script><aside></aside>',
    });
    for (const file of ["org-portraits.js", "org-inspector.css", "org-inspector.js"]) {
      if (url === origin + "/" + file) return route.fulfill({path:path.resolve(__dirname, "../web", file)});
    }
    errors.push(url);
    return route.abort();
  });
  await page.goto(origin);
  return page;
}

test("Same ID gives identical artwork at different sizes, after independent draws and a reload", async t => {
  const page = await fixture(t);
  const ids = ["coordinator", "engineering", "community", "marketing", "developers", "design", "visual"];
  const render = (ids, size) => page.evaluate(({ids, size}) => ids.map(id => {
    const svg = StudioPortrait.create(id, size);
    document.body.append(svg);
    const {width, height} = svg.getBoundingClientRect();
    if (!(svg instanceof SVGSVGElement) || width !== (size ?? 96) || height !== width ||
        svg.viewBox.baseVal.width !== svg.viewBox.baseVal.height) throw Error("Incorrect portrait bounds");
    return svg.innerHTML;
  }), {ids, size});
  const original = await render(ids);
  assert.equal(new Set(original).size, ids.length);
  assert.deepEqual((await render([...ids].reverse(), 48)).reverse(), original);
  await page.reload();
  assert.deepEqual(await render(ids, 150), original);
  assert.ok(await page.evaluate(() => {
    const xml = new XMLSerializer().serializeToString(document.querySelector("svg.studio-portrait"));
    const doc = new DOMParser().parseFromString(xml, "image/svg+xml");
    return doc.documentElement instanceof SVGSVGElement && !doc.querySelector("parsererror");
  }));
});

test("Drawings use only inline shapes and never include raw identifiers or external references", async t => {
  const page = await fixture(t);
  const count = await page.evaluate(() => {
    const out = new Set();
    for (let i = 0; i < 256; i++) {
      const svg = StudioPortrait.create('fictional-例-' + i + '"><image href="offsite">', 48);
      document.body.append(svg);
      if (svg.querySelector(":not(g, path, ellipse)") || /fictional|url\(|\shref=|\sid=|offsite/i.test(svg.outerHTML))
        throw Error("Unexpected reference in portrait");
      out.add(svg.innerHTML);
    }
    return out.size;
  });
  assert.equal(count, 256);
});

test("The inspector preserves identity after a profile edit and changes it on selection", async t => {
  const page = await fixture(t);
  const checks = await page.evaluate(async () => {
    const a = {id:"coordinator", parent_id:null, rank:"coordinator", sector:"studio", name:"A", role:"Lead", region:"Global"};
    const b = {...a, id:"design", parent_id:a.id, rank:"staff", name:"B", role:"Artist"};
    const api = StudioInspector.mount(document.querySelector("aside"), {
      request: async url => ({member:url.endsWith(a.id) ? a : b, events:[]}),
    });
    const result = [];
    for (const person of [a, a, b, a]) {
      await api.update([a, b], person.id, 1800000000);
      const portrait = document.querySelector(".si-identity svg.studio-portrait");
      result.push(portrait.getBoundingClientRect().width >= 40 &&
        portrait.innerHTML === StudioPortrait.create(person.id, 150).innerHTML);
      Object.assign(a, {name:"Updated", role:"Another role", region:"Another region"});
    }
    api.destroy();
    return result;
  });
  assert.deepEqual(checks, [true, true, true, true]);
});
