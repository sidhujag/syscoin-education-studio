// NODE_PATH must include playwright-core. Uses only local assets and intercepted requests.
const {test, before, after} = require("node:test");
const assert = require("node:assert/strict");
const {readFile} = require("node:fs/promises");
const path = require("node:path");
const {chromium} = require("playwright-core");

let browser;
before(async () => { browser = await chromium.launch({executablePath:process.env.CHROME_PATH}); });
after(async () => browser?.close());

const scope = "This example applies to regtest, not production.";
const note = "Keep this scope in mind. ".repeat(16) + "For testnet only.";
const full = (length, end) => "Verify the selected network. ".repeat(50).slice(0,length-end.length-1) + " " + end;

function example() {
  const slide = {
    headline:"Verification rule",
    explanation:"Every participant verifies the rule. " + "Change just one input. ".repeat(11) + scope,
    interaction:{kind:"checkpoint",prompt:"Which rule applies?",states:[
      {label:"Input",detail:"First observe the new field."},
      {label:"Result",detail:"Check the result against the original."},
    ]},
    visual:{kind:"reveal",transition:"lock",hero:"One rule"},
    source_ids:["spec"],
  };
  return {mode:"openai",editorial:{decision:"release"},result:{
    title:"What does verification prove?", caveats:[scope,note],
    sources:[{id:"spec",title:"Specification",url:"https://example.org/spec",status:"Reference design"}],
    slides:[slide,{...slide,headline:"Second case",explanation:"Read the evidence."}],
  }};
}

async function fixture(t, packet, view, query = "") {
  const page = await browser.newPage({reducedMotion:"reduce"});
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  t.after(async () => { await page.close(); assert.deepEqual(errors,[]); });
  const origin = "http://localhost:39810";
  await page.route("**/*", route => {
    const url = new URL(route.request().url());
    if (url.origin === origin) {
      if (url.pathname.endsWith("/packet")) return route.fulfill({json:packet});
      const asset = url.pathname.endsWith("/episode/") ? view+".html" : url.pathname.slice(1);
      if (/^(reader|story-player)\.(html|js|css)$/.test(asset)) {
        return route.fulfill({path:path.join(__dirname,"../web",asset)});
      }
    }
    errors.push(url.href);
    return route.abort();
  });
  await page.goto(origin+"/runs/"+"a".repeat(32)+"/episode/"+query);
  await page.waitForFunction(() => window.readerDuration > 0);
  return page;
}

test("Social cuts retain the entire claim, trailing regtest restriction and separate testnet caveat", async t => {
  const packet = example();
  assert.equal(note.length,417);
  const page = await fixture(t,packet,"reader","?render=social");
  const board = await page.evaluate(() => window.readerStoryboard);
  const text = board.shots.map(s => s.text).join(" ");
  assert.ok(text.includes(packet.result.slides[0].explanation));
  assert.ok(text.includes(note));
  assert.ok(board.shots.at(-1).end <= 90);
  for (const [width,height] of [[320,560],[720,1280]]) {
    await page.setViewportSize({width,height});
    assert.deepEqual(await overlaps(page),[]);
  }
});

async function overlaps(page) {
  return page.evaluate(() => {
    const problems = [];
    for (const direction of window.readerStoryboard.directions) {
      window.readerDirection(direction);
      for (const shot of window.readerStoryboard.shots) {
        window.readerSeek((shot.start+shot.end)/2);
        const [top,body,foot] = [".film-top",".film-body",".film-foot"].map(s => document.querySelector(s).getBoundingClientRect());
        if (document.querySelector(".film-text").textContent !== shot.text || body.top < top.bottom ||
            body.bottom > foot.top || foot.bottom > innerHeight) problems.push([direction,shot.start]);
      }
    }
    return problems;
  });
}

test("The social time limit never leaves a partial example on its own", async t => {
  const packet = example();
  packet.result.caveats = Array.from({length:8}, (_,i) => full(420,"Deployment exception "+i));
  const page = await fixture(t,packet,"reader","?render=social");
  const shots = await page.evaluate(() => window.readerStoryboard.shots);
  assert.doesNotMatch(shots.map(s => s.text).join(" "),/Every participant verifies/);
  assert.ok(shots.at(-1).end <= 90);
});

test("Six maximum-length source statuses fit all three film layouts", async t => {
  const packet = example();
  packet.result.sources = Array.from({length:6}, (_,i) => ({
    id:"s"+i,title:"Specification "+i,url:"https://example.org/"+i,status:full(120,"Testnet "+i),
  }));
  const slide = packet.result.slides[0];
  slide.source_ids = packet.result.sources.map(s => s.id);
  slide.headline = full(200,scope);
  slide.interaction.states = Array.from({length:4}, (_,i) => ({
    label:full(48,"Test "+i),detail:full(380,scope),
  }));
  const page = await fixture(t,packet,"reader","?render=vertical");
  await page.setViewportSize({width:1080,height:1920});
  assert.deepEqual(await overlaps(page),[]);
});

test("Long story text and evidence survive mobile layout, HTML export and replay", async t => {
  const packet = example();
  packet.result.presentation_format = "scroll-story";
  packet.result.title = full(245,scope);
  packet.result.caveats.push("🟢".repeat(400)+" Authorized only.");
  const slide = packet.result.slides[0];
  slide.headline = full(200,scope);
  slide.explanation = full(1250,scope);
  slide.interaction.states[0].detail = full(380,scope);
  const page = await fixture(t,packet,"story-player");
  await page.setViewportSize({width:320,height:560});
  const check = async () => {
    assert.equal(await page.locator("#story-title").textContent(),packet.result.title);
    assert.equal(await page.locator("#headline").textContent(),slide.headline);
    assert.equal(await page.locator("#summary").textContent(),slide.explanation);
    assert.equal(await page.locator("#state-detail").textContent(),slide.interaction.states[0].detail);
    assert.ok(await page.evaluate(() => ["#stage",".spread","#headline","#summary","#state-detail"].every(s => {
      const el = document.querySelector(s);
      return el.scrollWidth <= el.clientWidth+1 && (s === ".spread" || el.scrollHeight <= el.clientHeight+1);
    })));
    await page.locator("#evidence").click();
    const panel = await page.locator("#panel-body").textContent();
    for (const caveat of packet.result.caveats) assert.ok(panel.includes(caveat));
    await page.keyboard.press("Escape");
  };
  await check();
  const [file] = await Promise.all([page.waitForEvent("download"),page.locator("#download").click()]);
  const html = await readFile(await file.path(),"utf8");
  await page.goto("about:blank");
  await page.setContent(html);
  await check();
});

test("A filmed scroll story reaches the end of its full scope without opening a dialog", async t => {
  const packet = example();
  packet.result.presentation_format = "scroll-story";
  const page = await fixture(t,packet,"story-player","?render=vertical");
  await page.setViewportSize({width:320,height:560});
  await page.evaluate(() => window.readerSeek(window.readerDuration));
  const end = page.locator(".capture-notes p").last();
  assert.equal(await end.textContent(),note);
  assert.ok(await end.evaluate(el => el.getBoundingClientRect().bottom <= document.querySelector(".guidance").getBoundingClientRect().top+1));
});
