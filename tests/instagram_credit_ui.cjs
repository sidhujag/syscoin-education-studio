// node --test tests/instagram_credit_ui.cjs with playwright-core on NODE_PATH.
// The entire desk, captions and saved bylines are local fixtures. No account or service.
const { test, before, after } = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const { execFileSync } = require("node:child_process");
const { readFileSync, writeFileSync } = require("node:fs");
const { chromium } = require("playwright-core");
const origin = "http://localhost:39837", run = "a".repeat(32), set = "b".repeat(32), author = "c".repeat(32);
let browser;
before(async () => { browser = await chromium.launch({ headless: true, executablePath: process.env.CHROME_PATH }); });
after(async () => browser?.close());

async function fixture(t, { name = "Mira Vale", project = "Syscoin Studio", signed = true, width = 390 } = {}) {
  const sources = [{ id: "A", title: "Core specifications", url: "https://example.invalid/core" },
    { id: "B", title: "Data availability", url: "https://example.invalid/data" }];
  const slides = ["Can you check a file?", "Where are zkSYS bytes stored?", "W".repeat(55)].map((title, i) => ({
    title, body: i === 2 ? "W".repeat(170) : "One copy of the file lets a reader recompute the digest.",
    evidence_ids: i ? ["A", "B"] : ["A"],
  }));
  const credit = signed ? name + " · " + project : project;
  const caption = "Reading a digest\n\nRecompute the file digest.\n\n" + credit + "\n" + sources.map(s => s.url).join("\n");
  const campaign = { id: set, run_id: run, created_at: 1786420000, provider: "api", status: "approved", channels: ["instagram"],
    contributor_id: signed ? author : "", bylines: { instagram: { name, contributor_id: signed ? author : "", version: 1 } },
    sources, evidence: sources.map(s => ({ id: s.id, source_id: s.id, quote: s.title })),
    pieces: [{ channel: "instagram", revision: 1, status: "approved", title: "Reading a digest", body: "Recompute the file digest.",
      slides, evidence_ids: ["A", "B"], text: caption }] };
  const current = { id: author, name: "Renamed profile", version: 2, channels: ["instagram"], series: "New series" };
  const data = { runs: [{ id: run, topic: "One digest", eligible: true }], campaigns: [campaign], contributors: [current],
    attribution: "Syscoin Studio", model_provider: "api", model_available: true, model_configured: true,
    channels: [{ id: "instagram", label: "Instagram", max_chars: 1400, profile: "Current feed" }] };
  const page = await browser.newPage({ viewport: { width, height: 812 }, serviceWorkers: "block" });
  const errors = [];
  t.after(async () => { await page.close(); assert.deepEqual(errors, []); });
  page.setDefaultTimeout(10000);
  page.on("pageerror", error => errors.push(error.message));
  await page.addInitScript(() => {
    window.digestPixels = async canvas => {
      const pixels = canvas.getContext("2d").getImageData(0, 0, canvas.width, canvas.height);
      return Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", pixels.data)));
    };
    const draw = CanvasRenderingContext2D.prototype.fillText;
    CanvasRenderingContext2D.prototype.fillText = function(text, x, y, ...rest) {
      const bounds = this.measureText(text);
      (this.canvas.draws ||= []).push({ text, x, y, width: bounds.width,
        top: y - bounds.actualBoundingBoxAscent, bottom: y + bounds.actualBoundingBoxDescent });
      return draw.call(this, text, x, y, ...rest);
    };
  });
  const files = ["/media-art.css", "/media-art.js", "/outreach.css", "/outreach.js", "/syscoin-mark.svg", "/zksys-mark.svg"];
  await page.route("**/*", route => {
    const request = route.request(), url = new URL(request.url());
    if (url.origin === origin && request.method() === "GET") {
      if (url.pathname === "/api/outreach") return route.fulfill({ json: data });
      if (url.pathname === "/outreach/" || files.includes(url.pathname)) {
        return route.fulfill({ path: path.join(__dirname, "../web", url.pathname === "/outreach/" ? "outreach.html" : url.pathname) });
      }
    }
    errors.push(request.method() + " " + url.href);
    return route.abort();
  });
  await page.goto(origin + "/outreach/?set=" + set);
  const canvas = page.locator(".ma-preview canvas");
  await canvas.waitFor();
  return { page, canvas, data, caption, credit };
}

test("every signed slide, the ZIP and the standalone PNG use the same frozen caption credit", async t => {
  const { page, canvas, data, caption, credit } = await fixture(t, { project: "Syscoin Studio Editorial" });
  const hashes = [];
  for (let i = 0; i < 3; i++) {
    if (i) await page.getByRole("button", { name: "Next slide" }).click();
    const label = await canvas.getAttribute("aria-label");
    assert.ok(label.endsWith(credit));
    assert.ok(!label.includes(data.contributors[0].name));
    const draws = await canvas.evaluate(c => c.draws);
    assert.equal(draws.filter(d => d.text === credit && d.y > 1200).length, 1);
    hashes.push(await canvas.evaluate(c => window.digestPixels(c)));
    if (process.env.IG_CREDIT_SHOTS) writeFileSync(path.join(process.env.IG_CREDIT_SHOTS, "signed-" + i + ".png"),
      Buffer.from(await canvas.evaluate(c => c.toDataURL().split(",")[1]), "base64"));
  }
  const save = async selector => {
    const [file] = await Promise.all([page.waitForEvent("download", { timeout: 20000 }), page.click(selector)]);
    return file.path();
  };
  const png = await save(".ma-png"), zip = await save(".ma-zip");
  const [text, files] = JSON.parse(execFileSync("python3", ["-c", `
import base64, json, sys, zipfile
with zipfile.ZipFile(sys.argv[1]) as z:
    print(json.dumps([z.read("caption.txt").decode(), [base64.b64encode(z.read("%02d.png" % n)).decode() for n in range(1, 4)]]))
`, zip], { maxBuffer: 32 * 1024 * 1024 }));
  assert.equal(text, caption);
  assert.ok(readFileSync(png).equals(Buffer.from(files[2], "base64")));
  // Chromium may encode the same pixels differently for toDataURL and toBlob.
  const exported = await page.evaluate(async encoded => Promise.all(encoded.map(async file => {
    const bytes = Uint8Array.from(atob(file), c => c.charCodeAt(0));
    const image = await createImageBitmap(new Blob([bytes], { type: "image/png" }));
    const canvas = new OffscreenCanvas(image.width, image.height);
    canvas.getContext("2d").drawImage(image, 0, 0);
    image.close();
    return window.digestPixels(canvas);
  })), files);
  assert.deepEqual(exported, hashes);
});

test("a full-width pen name fits above the bottom margin and below both citations", async t => {
  const name = "W".repeat(42);
  const { page, canvas } = await fixture(t, { name, width: 320 });
  await page.getByRole("button", { name: "Next slide" }).click();
  const draws = await canvas.evaluate(c => c.draws);
  const [byline, project] = draws.slice(-2);
  assert.equal(byline.text, name);
  assert.equal(project.text, "Syscoin Studio");
  assert.ok(byline.x + byline.width <= 1012 && project.x + project.width <= 1012);
  assert.ok(draws.at(-3).bottom < byline.top && byline.bottom < project.top && project.bottom < 1310);
  if (process.env.IG_CREDIT_SHOTS) writeFileSync(path.join(process.env.IG_CREDIT_SHOTS, "wide.png"),
    Buffer.from(await canvas.evaluate(c => c.toDataURL().split(",")[1]), "base64"));
  await page.click("#new");
  const link = page.getByRole("link", { name: "Channel settings" });
  assert.equal(await link.getAttribute("href"), "/contributors/?contributor=" + author + "&view=channels");
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await page.selectOption("#contributor", "");
  assert.ok(await link.isHidden());
  assert.equal(await page.getAttribute("#contributor-channels", "href"), null);
});

for (const project of ["Syscoin Studio", "Syscoin education · AI-assisted"]) {
  test("unsigned captions keep only the original header credit for " + project, async t => {
    const { canvas } = await fixture(t, { signed: false, project });
    const draws = await canvas.evaluate(c => c.draws);
    assert.ok(draws.some(d => d.text === project && d.x === 151 && d.y === 87));
    assert.ok(!draws.some(d => /Mira Vale|Renamed profile|Current feed/.test(d.text)));
    assert.ok((await canvas.getAttribute("aria-label")).endsWith(project));
  });
}
