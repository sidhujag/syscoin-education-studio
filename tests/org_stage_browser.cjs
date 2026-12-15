// Offline Chromium fixtures only. All network requests and audio output are
// intercepted. Set STAGE_SHOTS to an existing directory for layout previews.
const { test, before, after } = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const { chromium } = require("playwright-core");
const origin = "http://localhost:39845";
const sample = {
  member_id:"coordinator", name:"Aster Venn", role:"Studio coordinator",
  answer:"We can start with a smaller question. What would we need to see to know the change worked?",
};
const second = {member_id:"marketing", name:"Romi Tejada", role:"Marketing lead", answer:"Here is the second example."};
let browser;
before(async () => { browser = await chromium.launch({executablePath:process.env.CHROME_PATH, args:["--mute-audio"]}); });
after(async () => browser?.close());

async function fixture(t) {
  const context = await browser.newContext({viewport:{width:1440,height:900}, serviceWorkers:"block"});
  const remote = await context.newPage(), page = await context.newPage();
  const errors = [], requests = [], records = new Map([[1,sample],[2,second]]);
  const f = {page, remote, requests, records, auth:true, voice:200};
  page.setDefaultTimeout(3000);
  remote.setDefaultTimeout(3000);
  t.after(async () => { await context.close(); assert.deepEqual(errors, []); });
  page.on("pageerror", e => errors.push(e.message));
  page.on("console", m => {
    if (m.type() === "error" && !/^Failed to load resource: .*status of (403|503)\b/.test(m.text())) errors.push(m.text());
  });
  await context.route("**/*", async route => {
    const request = route.request(), url = new URL(request.url());
    if (url.origin === origin && request.method() === "GET") {
      if (url.pathname === "/control") return route.fulfill({contentType:"text/html", body:"<!doctype html><title>Fixture</title>"});
      const file = url.pathname === "/organization/stage/" ? "org-stage.html" : url.pathname.slice(1);
      if (["org-stage.html", "org-stage.js", "org-stage.css", "org-portraits.js", "syscoin-mark.svg"].includes(file))
        return route.fulfill({path:path.resolve(__dirname, "../web", file)});
      const match = (url.pathname + url.search).match(/^\/api\/private\/organization\/(stage|voice)\?item=([1-9]\d*)$/);
      if (match) {
        const id = Number(match[2]), kind = match[1];
        requests.push(kind + id);
        if (!f.auth) return route.fulfill({status:403, json:{error:"private gate detail"}});
        if (kind === "voice") return route.fulfill({status:f.voice, contentType:"audio/wav", body:"fixture only"});
        return route.fulfill({json:{id, ...records.get(id), question:"private question", history:"private history"}});
      }
    }
    errors.push(url.href);
    return route.abort();
  });
  await remote.goto(origin + "/control");
  await context.addInitScript(() => {
    window.media = {starts:0,urls:new Set()};
    const create = URL.createObjectURL, revoke = URL.revokeObjectURL;
    URL.createObjectURL = blob => {
      const url = create(blob);
      media.urls.add(url);
      return url;
    };
    URL.revokeObjectURL = url => { media.urls.delete(url); revoke(url); };
    window.Audio = class {
      constructor() { media.player = this; this.load(); }
      load() { Object.assign(this, {paused:true, ended:false, currentTime:0, duration:20}); }
      removeAttribute() { this.src = ""; }
      pause() { this.paused = true; this.onpause?.(); }
      async play() {
        if (!media.urls.has(this.src)) throw Error("Unexpected media source");
        media.starts++;
        this.paused = this.ended = false;
        this.onplaying?.();
      }
    };
    const read = window.fetch;
    window.fetch = async (url, options) => {
      if (options.credentials !== "same-origin" || options.cache !== "no-store" ||
          options.redirect !== "error" || options.referrerPolicy !== "no-referrer") console.error("Insecure fetch");
      const result = await read(url, options);
      // An already decoded response can finish after cancellation.
      if (window.hold && url.endsWith(window.hold)) {
        const body = await result.arrayBuffer();
        await new Promise(resolve => { window.release = resolve; });
        return new Response(body, {headers:result.headers, status:result.status});
      }
      return result;
    };
  });
  f.open = async () => {
    const pair = await remote.evaluate(() => {
      const base = "studio-speaker-view";
      window.bus?.close();
      window.discovery?.close();
      window.locks ??= new BroadcastChannel(base);
      window.bus = null;
      window.ready = [];
      window.replies = [];
      const pair = crypto.randomUUID();
      const link = base + ":" + pair;
      window.discovery = new BroadcastChannel(link);
      discovery.onmessage = ({data}) => {
        ready.push(data);
        if (bus || !data.ready) return;
        window.bus = new BroadcastChannel(link + ":" + data.stage);
        bus.onmessage = e => replies.push(e.data);
        bus.postMessage({paired:true});
      };
      return pair;
    });
    f.url = origin + "/organization/stage/?item=1#" + pair;
    await page.goto(f.url);
    await page.locator("#sound:enabled").waitFor();
    assert.equal(page.url(), origin + "/organization/stage/");
  };
  await f.open();
  let selection = 0;
  f.send = data => remote.evaluate(packet => bus.postMessage(packet),
    "item_id" in data ? {selection:++selection,...data} : data);
  f.global = data => remote.evaluate(data => locks.postMessage(data), data);
  f.present = async id => {
    await f.send({item_id:id});
    await remote.waitForFunction(id => replies.some(m => m.presenting === id), id);
  };
  f.shot = async name => {
    if (process.env.STAGE_SHOTS) await page.screenshot({path:path.join(process.env.STAGE_SHOTS, "speaker-" + name + ".png")});
  };
  return f;
}

test("Nothing shown on entry or reload, only explicit selections with a matching ID", async t => {
  const f = await fixture(t), p = f.page;
  await f.shot("waiting");
  for (const data of [{item_id:0},{item_id:"1"},{item_id:1.5},{item_id:1,question:"private"},{ready:true}]) await f.send(data);
  await f.present(1);
  assert.deepEqual(f.requests, ["stage1"]);
  assert.equal(await p.locator("#name").innerText(), sample.name);
  assert.equal(await p.locator("#caption").innerText(), sample.answer);
  assert.doesNotMatch(await p.locator("body").textContent(), /private question|private history|private gate detail/);
  assert.equal(await p.evaluate(() => media.starts), 0);
  await f.shot("speaker");
  f.records.set(3, {...second, id:1});
  await f.send({item_id:3});
  await p.getByText(/Answer unavailable/).waitFor();
  await f.remote.waitForFunction(() => replies.some(m => m.cleared === 3));
  assert.equal(await p.locator("#caption").textContent(), "");
  await f.present(2);
  await p.reload();
  await f.remote.waitForFunction(() => replies.some(m => m.closed));
  assert.ok(await p.locator("#scene").isHidden());
  assert.ok(await p.locator("#sound").isDisabled());
  assert.deepEqual(f.requests, ["stage1", "stage3", "stage2"]);
  assert.ok(await p.evaluate(() => !sessionStorage.length && !localStorage.length && !document.querySelector(".studio-portrait")));
});

test("Sound requires a click, pause and replay are local, clear revokes all media", async t => {
  const f = await fixture(t), p = f.page;
  await p.getByRole("button", {name:"Enable sound"}).click();
  assert.deepEqual(f.requests, []);
  await f.present(1);
  await p.getByRole("button", {name:"Pause"}).waitFor();
  assert.deepEqual(f.requests, ["stage1","voice1"]);
  await p.evaluate(() => { media.player.currentTime = 7; media.player.ontimeupdate(); });
  await f.shot("playing");
  await p.getByRole("button", {name:"Pause"}).click();
  assert.ok(await p.evaluate(() => media.player.paused));
  await p.getByRole("button", {name:"Resume"}).click();
  await p.evaluate(() => {
    Object.assign(media.player, {ended:true, paused:true, currentTime:20});
    media.player.onended();
  });
  await p.getByRole("button", {name:"Replay"}).click();
  assert.equal(await p.evaluate(() => media.player.currentTime), 0);
  await p.getByRole("button",{name:"Captions"}).click();
  assert.ok(await p.locator("#caption").isHidden());
  await p.getByRole("button",{name:"Clear"}).click();
  await f.remote.waitForFunction(() => replies.some(m => m.cleared === 1));
  assert.equal(await p.locator("#sound").getAttribute("aria-pressed"), "true");
  assert.ok(await p.evaluate(() => media.player.paused && !media.player.src && !media.urls.size));
  assert.equal(await p.locator("#name").textContent(), "");
  assert.equal(await p.locator("#caption").textContent(), "");
});

test("Late data and voice responses cannot replace the newer selection or refill a cleared tab", async t => {
  const f = await fixture(t), p = f.page;
  await p.evaluate(() => window.hold = "stage?item=1");
  await f.send({item_id:1});
  await p.waitForFunction(() => window.release);
  await f.present(2);
  await p.evaluate(() => { release(); window.release = null; window.hold = "voice?item=2"; });
  await p.getByRole("button", {name:"Enable sound"}).click();
  await p.waitForFunction(() => window.release);
  assert.equal(await p.locator("#name").innerText(), second.name);
  await f.send({clear:true});
  await p.locator("#scene").waitFor({state:"hidden"});
  await p.evaluate(() => { release(); window.hold = ""; });
  await p.evaluate(() => new Promise(resolve => requestAnimationFrame(() => resolve())));
  assert.equal(await p.evaluate(() => media.starts), 1);
  assert.ok(await p.evaluate(() => !media.urls.size && !document.querySelector(".studio-portrait")));
  await f.remote.waitForFunction(() => replies.some(m => m.closed));
  assert.deepEqual(await f.remote.evaluate(() => replies), [{presenting:2,selection:2},{closed:true}]);
});

test("Session expiry during playback clears immediately on the next check or audio denial", async t => {
  const f = await fixture(t), p = f.page;
  await p.clock.install();
  await f.present(1);
  await p.getByRole("button",{name:"Enable sound"}).click();
  await p.getByRole("button",{name:"Pause"}).waitFor();
  f.auth = false;
  await p.clock.fastForward(15001);
  await p.locator("#scene").waitFor({state:"hidden"});
  assert.ok(await p.evaluate(() => media.player.paused && !media.urls.size));
  assert.deepEqual(f.requests, ["stage1","voice1","stage1"]);
  await f.remote.waitForFunction(() => replies.some(m => m.closed));
  f.auth = true;
  f.voice = 403;
  await f.open();
  await f.present(2);
  await p.getByRole("button",{name:"Enable sound"}).click();
  await p.locator("#scene").waitFor({state:"hidden"});
  await f.remote.waitForFunction(() => replies.some(m => m.closed));
  assert.doesNotMatch(await p.locator("body").textContent(), /private gate detail|Romi|second example/);
});

test("Repeated selections acknowledge the existing speaker, failed audio keeps readable captions", async t => {
  const f = await fixture(t), p = f.page;
  f.records.set(1, {...sample, answer:'An example <img src="offsite"> is text.'});
  await f.present(1);
  await f.send({item_id:1});
  await f.remote.waitForFunction(() => replies.filter(m => m.presenting === 1).length === 2);
  assert.deepEqual(f.requests, ["stage1"]);
  assert.equal(await p.locator("#caption img").count(), 0);
  await p.getByRole("button", {name:"Captions"}).click();
  f.voice = 503;
  await p.getByRole("button", {name:"Enable sound"}).click();
  await p.getByRole("button", {name:"Retry audio"}).waitFor();
  assert.equal(await p.locator("#caption").innerText(), f.records.get(1).answer);
  f.voice = 200;
  await p.getByRole("button", {name:"Retry audio"}).click();
  await p.getByRole("button", {name:"Pause"}).waitFor();
  await p.getByRole("button", {name:"Clear"}).click();
  await f.remote.waitForFunction(() => replies.some(m => m.cleared === 1));
  assert.ok(await p.evaluate(() => media.player.paused && !media.urls.size));
  assert.equal(await p.locator("#sound").getAttribute("aria-pressed"), "true");
  await f.present(2);
  await p.getByRole("button", {name:"Pause"}).waitFor();
  assert.equal(await p.evaluate(() => media.urls.size), 1);
  assert.deepEqual(f.requests, ["stage1","voice1","voice1","stage2","voice2"]);
  assert.equal(await p.locator("#caption").innerText(), second.answer);
  await p.getByRole("button", {name:"Sound on"}).click();
  assert.ok(await p.evaluate(() => media.player.paused && !media.urls.size));
});

test("Automatic caption paging yields to manual reading until Follow voice", async t => {
  const f = await fixture(t), p = f.page;
  f.records.set(1, {...sample, answer:(sample.answer + " ").repeat(8)});
  await p.setViewportSize({width:320,height:568});
  await p.getByRole("button",{name:"Enable sound"}).click();
  await f.present(1);
  await p.getByRole("button",{name:"Pause"}).waitFor();
  const move = seconds => p.evaluate(s => { media.player.currentTime = s; media.player.ontimeupdate(); }, seconds);
  const pageNumber = () => p.locator("#position").innerText();
  const first = await pageNumber();
  await move(12);
  assert.notEqual(await pageNumber(), first);
  await p.getByRole("button",{name:"Previous caption"}).click();
  const reading = await pageNumber();
  await move(19);
  assert.equal(await pageNumber(), reading);
  await f.shot("manual-320");
  await p.getByRole("button",{name:"Follow voice"}).click();
  assert.notEqual(await pageNumber(), reading);
  assert.ok(await p.evaluate(() => document.body.scrollWidth <= innerWidth && document.body.scrollHeight <= innerHeight));
});

test("All 800 characters fit across readable caption pages, including on phones", async t => {
  const f = await fixture(t), p = f.page;
  const answer = (sample.answer + " ").repeat(10).slice(0, 730) + "One last detail. " + "A".repeat(53);
  assert.equal(answer.length, 800);
  f.records.set(1, {...sample, answer});
  await f.present(1);
  const next = p.getByRole("button",{name:"Next caption"}), previous = p.getByRole("button",{name:"Previous caption"});
  for (const [width,height] of [[1440,900],[1280,720],[840,650],[390,844],[320,568]]) {
    await p.setViewportSize({width, height});
    await p.evaluate(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => r()))));
    while (await previous.isEnabled()) await previous.click();
    await f.shot("captions-" + width);
    let collected = "";
    for (let i=0; i<30; i++) {
      const layout = await p.evaluate(() => {
        const box = document.getElementById("caption");
        return {x:document.body.scrollWidth - innerWidth, y:document.body.scrollHeight - innerHeight,
          clipped:box.scrollHeight > box.clientHeight || box.scrollWidth > box.clientWidth};
      });
      assert.ok(layout.x <= 0 && layout.y <= 0 && !layout.clipped, width + " " + JSON.stringify(layout));
      collected += await p.locator("#caption").textContent();
      if (await next.isDisabled()) break;
      await next.click();
    }
    assert.equal(collected, answer);
  }
});

test("Clearing a reply keeps audio armed for the next speaker until owner lock", async t => {
  const f=await fixture(t), p=f.page;
  await p.getByRole("button",{name:"Enable sound"}).click();
  await p.evaluate(() => window.hold = "voice?item=1");
  await f.present(1);
  await p.waitForFunction(() => window.release);
  await f.send({blank:true});
  await p.locator("#scene").waitFor({state:"hidden"});
  await p.evaluate(() => { release(); window.hold = ""; });
  await p.getByRole("button",{name:"Sound on"}).waitFor();
  assert.ok(await p.evaluate(() => media.player.paused && !media.urls.size && media.starts === 1));
  assert.equal(await p.locator("#caption").textContent(), "");
  await f.present(2);
  await p.getByRole("button",{name:"Pause"}).waitFor();
  assert.deepEqual(f.requests,["stage1","voice1","stage2","voice2"]);
  await f.send({clear:true});
  await p.locator("#scene").waitFor({state:"hidden"});
  await p.getByRole("button",{name:"Enable sound"}).waitFor();
  assert.ok(await p.locator("#sound").isDisabled());
  await f.remote.waitForFunction(() => replies.some(m => m.closed));
  assert.deepEqual(await f.remote.evaluate(() => replies), [{presenting:1,selection:1},{presenting:2,selection:2},{closed:true}]);
});

test("Duplicating a speaker link cannot capture or play the paired answer", async t => {
  const f = await fixture(t), p = f.page;
  await p.locator("#sound").click();
  const duplicate = await p.context().newPage();
  await duplicate.goto(f.url);
  await f.remote.waitForFunction(() => ready.length === 2);
  assert.ok(await f.remote.evaluate(() => ready[0].stage !== ready[1].stage));
  assert.ok(await duplicate.locator("#sound").isDisabled());
  await f.present(1);
  await p.getByRole("button", {name:"Pause"}).waitFor();
  assert.deepEqual(f.requests, ["stage1", "voice1"]);
  assert.equal(await duplicate.locator("#caption").textContent(), "");
  assert.equal(await duplicate.evaluate(() => media.starts), 0);
  await duplicate.close();
  await f.send({item_id:1});
  await f.remote.waitForFunction(() => replies.filter(m => m.presenting === 1).length === 2);
  assert.ok(await p.evaluate(() => !media.player.paused && media.urls.size === 1));
  assert.equal(f.requests.filter(x => x === "voice1").length, 1);
});

test("Unrelated owner traffic cannot interrupt the active pair, global lock disarms it", async t => {
  const f = await fixture(t), p = f.page;
  const idle = await p.context().newPage();
  await idle.goto(origin + "/control");
  await p.locator("#sound").click();
  await f.present(1);
  await p.getByRole("button",{name:"Pause"}).waitFor();
  await idle.evaluate(() => {
    const other = new BroadcastChannel("studio-speaker-view:" + crypto.randomUUID() + ":" + crypto.randomUUID());
    other.postMessage({clear:true});
    other.close();
  });
  await idle.close();
  await f.global({item_id:2});
  await f.global({blank:true});
  await f.send({item_id:1});
  await f.remote.waitForFunction(() => replies.filter(m => m.presenting === 1).length === 2);
  assert.equal(await p.locator("#caption").innerText(), sample.answer);
  assert.ok(await p.evaluate(() => !media.player.paused));
  await f.global({clear:true});
  await f.remote.waitForFunction(() => replies.some(m => m.closed));
  assert.ok(await p.evaluate(() => media.player.paused && !media.urls.size));
  assert.ok(await p.locator("#sound").isDisabled());
  await f.send({item_id:2});
  await p.evaluate(() => new Promise(resolve => requestAnimationFrame(() => resolve())));
  assert.equal(await p.locator("#caption").textContent(), "");
  assert.ok(f.requests.every(x => x === "stage1" || x === "voice1"));
});

test("Rechecking a changed answer releases its ID, closing the tab releases the pair", async t => {
  const f = await fixture(t), p = f.page;
  await f.present(1);
  f.records.set(1, {...sample, answer:"Edited after selection."});
  await p.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
  await f.remote.waitForFunction(() => replies.some(m => m.cleared === 1));
  assert.equal(await p.locator("#caption").textContent(), "");
  await f.present(2);
  await p.close();
  await f.remote.waitForFunction(() => replies.some(m => m.closed));
  assert.deepEqual(await f.remote.evaluate(() => replies), [{presenting:1,selection:1},{cleared:1,selection:1},{presenting:2,selection:2},{closed:true}]);
});
