// Inert public navigation and table shape. No app, data source, requests or activation.
const fs = require("node:fs"), path = require("node:path"), assert = require("node:assert/strict");
const { test, before, after } = require("node:test"), { chromium, webkit } = require("playwright-core");
const css = ["style.css", "apps-shell.css", "apps.css"]
  .map(file => fs.readFileSync(path.join(__dirname, "../portal", file), "utf8")).join("\n");
const engine = process.env.STUDIO_STATIC_WEBKIT === "1" ? webkit : chromium;
let browser;
before(async () => {
  browser = await engine.launch(engine === chromium
    ? { executablePath: process.env.CHROME_PATH, ignoreDefaultArgs: ["--hide-scrollbars"] } : {});
});
after(() => browser?.close());

const markup = {
  nav: '<header><div class="mast shell"><a class="brand">Studio</a><nav id="nav" aria-label="Example navigation"><button type="button">Overview</button><span class="apps-nav">'
    + Array.from({ length: 12 }, (_, i) => '<button type="button">Example shortcut ' + (i + 1) + '</button>').join("")
    + '</span></nav></div></header>',
  table: '<section class="ap-panel" style="height:640px"><div></div><div></div><div class="ap-scroll"><div class="ap-content"><div class="ap-result"><div class="ap-table-wrap"><div class="ap-table" tabindex="0" role="region" aria-label="Example table"><table><thead><tr>'
    + Array.from({ length: 6 }, (_, i) => '<th scope="col"><span class="ap-label-text">FictionalComparisonLabel' + (i + 1) + '</span></th>').join("")
    + '</tr></thead><tbody><tr>'
    + Array.from({ length: 6 }, (_, i) => '<td><bdi>Fictional example value ' + (i + 1) + '</bdi></td>').join("")
    + '</tr></tbody></table></div></div></div></div></div><div></div></section>'
};
const contrast = (first, second) => {
  const luminance = color => color.split(",").map(Number).map(v => v / 255)
    .map(v => v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4)
    .reduce((sum, v, i) => sum + v * [.2126, .7152, .0722][i], 0);
  const a = luminance(first), b = luminance(second);
  return (Math.max(a, b) + .05) / (Math.min(a, b) + .05);
};
async function movingPaint(page, before, after, state) {
  return page.evaluate(async ({ before, after, state }) => {
    async function decode(bytes) {
      const blob = new Blob([new Uint8Array(bytes)], { type: "image/png" });
      let image;
      try { image = await createImageBitmap(blob); }
      catch {
        image = new Image();
        image.src = "data:image/png;base64," + btoa(bytes.map(v => String.fromCharCode(v)).join(""));
        await image.decode();
      }
      const canvas = document.createElement("canvas");
      canvas.width = image.width; canvas.height = image.height;
      const ctx = canvas.getContext("2d");
      ctx.drawImage(image, 0, 0); image.close?.();
      return { width: canvas.width, height: canvas.height, rgba: ctx.getImageData(0, 0, canvas.width, canvas.height).data };
    }
    const [a, b] = await Promise.all([before, after].map(decode));
    if (a.width !== b.width || a.height !== b.height) throw Error("Viewport raster size changed");
    const rgb = (image, x, y) => [...image.rgba.slice((y * image.width + x) * 4, (y * image.width + x) * 4 + 3)].join(",");
    const thumb = state.color.match(/rgb\(([^)]+)\)/)?.[1].split(/[ ,]+/).join(",") || null;
    const transitions = new Map();
    const add = key => transitions.set(key, (transitions.get(key) || 0) + 1);
    // Restrict sampling to the actual native scrollbar gutter. Content,
    // table labels, selection, border and focus rings are not contrast evidence.
    const left = Math.max(0, Math.ceil(state.rect.left) + 2), right = Math.min(a.width, Math.floor(state.rect.right) - 2);
    const bottom = Math.min(a.height, Math.floor(state.rect.bottom - state.borderBottom)), top = Math.max(0, bottom - state.gutter);
    for (let y = top; y < bottom; y++) for (let x = left; x < right; x++) {
      const from = rgb(a, x, y), to = rgb(b, x, y);
      if (from !== to) add(from + ">" + to);
    }
    // A real thumb must move both into and out of painted track pixels.
    // The header track is transparent over a slight gradient: its RGB
    // need not be identical at the two physical positions.
    const sorted = [...transitions].sort((a, b) => b[1] - a[1]);
    let matched = null;
    if (thumb) {
      const leave = sorted.find(([key]) => key.startsWith(thumb + ">"));
      const enter = sorted.find(([key]) => key.endsWith(">" + thumb));
      if (leave && enter) matched = { from: thumb, to: leave[0].split(">")[1], reverseTrack: enter[0].split(">")[0],
        count: leave[1], reverse: enter[1], paired: Math.min(leave[1], enter[1]) };
    } else {
      const pairs = [];
      for (const [key, count] of transitions) {
        const [from, to] = key.split(">");
        const reverse = transitions.get(to + ">" + from) || 0;
        if (count && reverse) pairs.push({ from, to, count, reverse, paired: Math.min(count, reverse) });
      }
      pairs.sort((a, b) => b.paired - a.paired); matched = pairs[0] || null;
    }
    return { thumb, matched, transitions: sorted.slice(0, 8) };
  }, { before: [...before], after: [...after], state });
}
for (const kind of ["nav", "table"]) for (const width of [390, 1180]) for (const dir of ["ltr", "rtl"]) for (const forced of ["none", "active"])
test("Native horizontal scrollbar contrast " + [kind, width, dir, forced].join(" "), async t => {
  const p = await browser.newPage({ viewport: { width, height: 640 }, offline: true, serviceWorkers: "block",
    reducedMotion: "reduce", forcedColors: forced, colorScheme: "dark" });
  t.after(() => p.close());
  const requests = [], errors = [];
  p.on("pageerror", e => errors.push(e.message));
  await p.route("**/*", request => { requests.push(request.request().url()); return request.abort(); });
  await p.setContent('<!doctype html><html dir="' + dir + '"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'
    + css + '</style>' + markup[kind] + '</html>');
  const selector = kind === "nav" ? "#nav" : ".ap-table", region = p.locator(selector);
  const state = () => region.evaluate(e => {
    const r = e.getBoundingClientRect(), style = getComputedStyle(e);
    const borderTop = parseFloat(style.borderTopWidth), borderBottom = parseFloat(style.borderBottomWidth);
    return { rect: r.toJSON(), gutter: e.offsetHeight - e.clientHeight - borderTop - borderBottom,
      extent: e.scrollWidth - e.clientWidth, scroll: e.scrollLeft, width: style.scrollbarWidth,
      color: style.scrollbarColor, forced: matchMedia("(forced-colors:active)").matches, borderBottom };
  });
  await region.evaluate(e => {
    window.wheelTrusted = false; window.wheelEnded = false; window.activations = [];
    e.addEventListener("wheel", ev => { if (ev.isTrusted) window.wheelTrusted = true; }, { passive: true });
    e.addEventListener("scrollend", ev => { if (ev.isTrusted && ev.target === e && wheelTrusted) window.wheelEnded = true; });
    document.addEventListener("click", e => { activations.push(e.type); e.preventDefault(); }, true);
  });
  const initial = await state();
  assert.ok(initial.extent > 1 && initial.rect.width > 100, JSON.stringify(initial));
  const shot = () => p.screenshot({ scale: "css", animations: "disabled", caret: "hide" });
  const ready = await shot();
  await p.mouse.move(initial.rect.x + initial.rect.width / 2, initial.rect.y + initial.rect.height / 2);
  await p.mouse.wheel((dir === "ltr" ? 1 : -1) * Math.min(300, initial.extent), 0);
  await p.waitForFunction(() => wheelTrusted && wheelEnded, undefined, { timeout: 5000 });
  const moved = await state(), after = await shot();
  assert.ok(Math.abs(moved.scroll - initial.scroll) > 1);
  assert.deepEqual({ ...moved, scroll: initial.scroll }, initial, "Horizontal wheel preserves all other geometry");
  const paint = await movingPaint(p, ready, after, initial);
  const pair = paint.matched, ratio = pair ? Math.min(contrast(pair.from, pair.to), contrast(pair.from, pair.reverseTrack || pair.to)) : null;
  console.log("HORIZONTAL_SCROLLBAR_NATIVE", JSON.stringify({ engine: engine.name(), kind, width, dir, forced, initial, moved, paint, ratio }));
  if (forced === "none") {
    if (engine === chromium || initial.gutter > 0 || pair) {
      assert.ok(pair && pair.paired > 5 && ratio >= 3, JSON.stringify({ paint, ratio, initial }));
    } else {
      assert.equal(engine, webkit, "An unpainted native overlay is not contrast evidence");
      assert.equal(initial.gutter, 0);
    }
    assert.equal(paint.thumb, "102,132,120");
  } else {
    assert.ok(initial.forced);
    if (engine === chromium) assert.equal(initial.color, "auto");
    else assert.ok(!initial.color.includes("102, 132, 120"), "Forced colors do not inherit the new custom thumb");
    if (engine === chromium || initial.gutter > 0) {
      assert.ok(pair && pair.paired > 5 && ratio >= 3, JSON.stringify({ paint, ratio, initial }));
    }
  }
  if (kind === "nav") {
    await region.getByRole("button").first().focus();
    await p.keyboard.press("Tab");
    assert.ok(await region.getByRole("button").nth(1).evaluate(e => e === document.activeElement && e.matches(":focus-visible")));
  } else {
    await p.keyboard.press("Tab");
    assert.ok(await region.evaluate(e => e === document.activeElement && e.matches(":focus-visible")));
  }
  assert.deepEqual(await p.evaluate(() => activations), []);
  assert.deepEqual(requests, []); assert.deepEqual(errors, []);
});
