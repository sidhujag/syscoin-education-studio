// Offline Chromium checks. Run with node --test tests/org_tree_browser.cjs.
const { test, before, after } = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const { chromium } = require("playwright-core");

const now = 1800000000;
let browser;
before(async () => { browser = await chromium.launch(); });
after(async () => { await browser?.close(); });

function person(id, parent_id, sector, name, rank = "manager") {
  return { id, parent_id, sector, name, rank, region:"Global", role:rank === "staff" ? "Regional editor" : "Team manager",
    working:false, pending:0, attention:0, last_at:null };
}
function roster() {
  const people = [person("coordinator", null, "studio", "Aster Venn", "coordinator")];
  for (const [key, name] of Object.entries({ engineering:"Mika Soren", marketing:"Romi Tejada",
    community:"Idris Noll", developers:"Suki Verne" })) {
    people.push(person(key, "coordinator", key, name));
    for (let i = 0; i < (key === "community" ? 6 : 2); i++) {
      const m = person(key + i, key, key, "Manager " + (i + 1));
      if (key === "community") m.region = i ? "Europe" : "Spanish-speaking communities";
      people.push(m, person(m.id + "-staff", m.id, key, "Editorial staff " + i, "staff"));
    }
  }
  return people;
}

async function fixture(t, touch = false, observeResize = true) {
  const page = await browser.newPage({hasTouch:touch, viewport:{width:1024,height:850}});
  if (!observeResize) await page.addInitScript(() => {
    window.ResizeObserver = class { observe() {} disconnect() {} };
  });
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  page.on("console", m => { if (m.type() === "error") errors.push(m.text()); });
  t.after(async () => { await page.close(); assert.deepEqual(errors, []); });
  await page.route("**/*", request => {
    const url = new URL(request.request().url());
    if (url.origin === "http://localhost:8000") {
      if (url.pathname === "/") return request.fulfill({
        contentType:"text/html; charset=utf-8",
        headers:{"Content-Security-Policy":"default-src 'none'; script-src 'self'; style-src 'self'"},
        body:'<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1">' +
          '<link rel="stylesheet" href="/dashboard.css"><link rel="stylesheet" href="/org-tree.css">' +
          '<script defer src="/org-tree.js"></script><main><div id="host"></div></main><input aria-label="Search">',
      });
      if (["/dashboard.css","/org-tree.css","/org-tree.js"].includes(url.pathname)) {
        return request.fulfill({path:path.join(__dirname, "../web", url.pathname)});
      }
    }
    errors.push(url.href);
    return request.abort();
  });
  await page.goto("http://localhost:8000/");
  await page.evaluate(({people, now}) => {
    const host = document.getElementById("host");
    host.style.margin = "12px";
    window.people = people;
    window.clicks = [];
    window.selectMember = (id, at = now) => window.tree.update(window.people, id, at);
    window.tree = window.StudioTree.mount(host, id => { window.clicks.push(id); window.selectMember(id); });
    window.selectMember("coordinator");
  }, {people:roster(), now});
  return page;
}

async function resize(page, width) {
  await page.setViewportSize({width, height:850});
  await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
}

test("Connected, readable overview, responsive focus and touch controls", async t => {
  const p = await fixture(t,true);
  for (const width of [320,390,530,580,768,864,1024]) {
    await resize(p, width);
    const layout = await p.evaluate(() => {
      const lens = document.querySelector(".st-lens");
      const cols = [...document.querySelectorAll(".st-tools > *")].map(el => el.getBoundingClientRect()).filter(b => b.width);
      return {overflow:document.body.scrollWidth > innerWidth || lens.scrollWidth > lens.clientWidth+1,
        crossed:cols.slice(1).some((b, i) => cols[i].right > b.left), wires:lens.querySelectorAll(".st-wires path").length};
    });
    assert.ok(!layout.overflow && !layout.crossed && layout.wires >= 5, width + " " + JSON.stringify(layout));
  }
  await p.locator('[data-member="community0"]').focus();
  await resize(p, 320);
  assert.ok(await p.locator('[data-member="community0"]').evaluate(el => el === document.activeElement));
  await p.getByRole("button", {name:"Hide 6 reports for Idris Noll"}).tap();
  assert.equal(await p.locator('[data-member="community0"]').count(), 0);
  await p.getByRole("button", {name:"Show 6 reports for Idris Noll"}).tap();
  await p.getByRole("button", {name:/View all 6 reports/}).tap();
  assert.equal(await p.locator(".st-head").count(), 6);
  await p.getByRole("button", {name:"All teams"}).tap();
  assert.deepEqual(await p.evaluate(() => window.clicks), ["community","coordinator"]);
});

test("The keyboard can drill, return and zoom without stealing external search focus", async t => {
  const p = await fixture(t);
  const key = () => p.evaluate(() => document.activeElement.dataset.member);
  await p.locator('[data-member="engineering"]').focus();
  await p.keyboard.press("ArrowRight");
  assert.equal(await key(), "marketing");
  assert.ok(await p.evaluate(() => {
    const current = document.activeElement;
    window.selectMember("coordinator");
    return current === document.activeElement;
  }));
  await p.keyboard.press("Enter");
  assert.equal(await key(), "marketing");
  await p.keyboard.press("End");
  assert.equal(await key(), "marketing1");
  await p.keyboard.press("Space");
  assert.equal(await key(), "marketing1");
  await p.keyboard.press("Escape");
  assert.equal(await key(), "marketing");
  await p.keyboard.press("=");
  assert.equal(await p.locator(".st-reset").innerText(), "115%");
  assert.ok(await p.evaluate(() => document.body.scrollWidth <= innerWidth));
  await p.getByRole("button",{name:"Reset zoom"}).click();
  assert.equal(await p.locator(".st-reset").innerText(), "100%");
  await p.getByRole("textbox").focus();
  await p.evaluate(() => window.selectMember("community5-staff"));
  assert.ok(await p.getByRole("textbox").evaluate(el => el === document.activeElement));
  assert.equal(await p.locator(".st-picked button[aria-current]").getAttribute("data-member"), "community5-staff");
  await p.evaluate(() => { window.tree.destroy(); window.selectMember("community"); });
  assert.equal(await p.locator("#host > *").count(), 0);
});

test("Only observed work pulses, and time, alerts and queue counts follow refreshed data", async t => {
  const p = await fixture(t);
  assert.equal(await p.locator(".st-work,.st-time,.st-dot").count(), 0);
  await p.evaluate(now => {
    Object.assign(people[1], {working:true});
    Object.assign(people[0], {last_at:now-180,attention:3,pending:4});
    Object.assign(people[2], {last_at:now+180});
    window.selectMember("coordinator");
  }, now);
  assert.equal(await p.locator(".st-work").count(), 1);
  assert.equal(await p.locator(".st-time").count(), 1);
  assert.equal(await p.locator(".st-hub .st-time").innerText(), "3m");
  assert.equal(await p.locator(".st-hub .st-alert").innerText(), "3");
  assert.equal(await p.locator(".st-hub .st-queue").innerText(), "4");
  await p.emulateMedia({reducedMotion:"reduce"});
  assert.equal(await p.locator(".st-work .st-dot").evaluate(el => getComputedStyle(el,"::before").animationName), "none");
  await p.evaluate(now => { people[1].working = false; window.selectMember("coordinator", (now+60)*1000); }, now);
  assert.equal(await p.locator(".st-work").count(), 0);
  assert.equal(await p.locator(".st-hub .st-time").innerText(), "4m");
});

test("Collapsed branches identify a hidden worker and distinguish the latest contributor", async t => {
  const p = await fixture(t);
  await p.getByRole("button", {name:"Collapse teams"}).click();
  const community = p.locator('[data-member="community"]');
  await community.focus();
  await p.evaluate(now => {
    const person = id => people.find(m => m.id === id);
    Object.assign(person("community5-staff"), {name:"Ada Neri", working:true});
    Object.assign(person("community1-staff"), {name:"Sol Miret", last_at:now-124});
    Object.assign(person("community1"), {pending:3});
    Object.assign(person("community"), {last_at:now-600});
    Object.assign(person("marketing0-staff"), {last_at:now+600, pending:10});
    window.selectMember("coordinator");
  }, now);
  assert.equal(await p.locator(".st-work,.st-dot,.st-leaf").count(), 0);
  assert.equal(await p.locator(".st-team-work").count(), 2);
  assert.equal(await p.locator(".st-wires .st-live").count(), 1);
  assert.equal(await p.locator(".st-worker").innerText(), "Ada Neri");
  assert.equal(await community.locator(".st-team-time").innerText(), "2m");
  assert.equal(await p.locator(".st-hub .st-team-time").innerText(), "2m");
  assert.equal(await p.locator('[data-member="marketing"] .st-meta').count(), 0);
  assert.equal(await p.locator(".st-picked [aria-current]").getAttribute("data-member"), "coordinator");
  const label = await community.getAttribute("aria-label");
  assert.match(label, /Ada Neri is working on this team/);
  assert.match(label, /Last team contribution by Sol Miret 2 minutes ago/);
  assert.match(label, /Last work 10 minutes ago/);
  assert.equal(await community.getAttribute("title"), label);
  assert.ok(await community.evaluate(el => {
    people.find(m => m.id === "community1-staff").pending++;
    window.selectMember("coordinator");
    return el === document.activeElement;
  }));
  await p.getByRole("button", {name:"Show 6 reports for Idris Noll"}).click();
  assert.ok(await p.locator('[data-member="community1"] .st-queue').isVisible());
  assert.equal(await p.locator(".st-more.st-live").count(), 1);
  await p.locator(".st-more").click();
  assert.match(await p.locator('[data-member="community5"]').getAttribute("aria-label"), /Ada Neri/);
  await p.evaluate(() => {
    people.find(m => m.id === "community5-staff").working = false;
    window.selectMember("community");
  });
  assert.equal(await p.locator(".st-live,.st-team-work,.st-work").count(), 0);
});

test("Team times advance from server time and never turn into simulated activity", async t => {
  const p = await fixture(t);
  const hub = p.locator(".st-hub");
  await p.evaluate(now => {
    Object.assign(people.find(m => m.id === "engineering0-staff"), {last_at:now-25});
    Object.assign(people.find(m => m.id === "marketing1-staff"), {last_at:now+7200});
    window.selectMember("coordinator");
  }, now);
  assert.equal(await hub.locator(".st-team-time.st-recent").innerText(), "<1m");
  assert.match(await hub.locator("button").getAttribute("title"), /less than a minute ago/);
  await p.evaluate(now => window.selectMember("coordinator", (now+3575)*1000), now);
  assert.equal(await hub.locator(".st-team-time").innerText(), "1h");
  assert.equal(await p.locator(".st-live,.st-work,.st-recent,.st-team-work,.st-dot").count(), 0);
  await p.evaluate(now => {
    people[0].last_at = now;
    window.selectMember("coordinator");
  }, now);
  assert.equal(await hub.locator(".st-time").innerText(), "<1m");
  assert.equal(await hub.locator(".st-team-time").count(), 0);
  await p.evaluate(() => {
    people.forEach(m => { m.last_at = null; });
    window.selectMember("coordinator");
  });
  assert.match(await p.locator(".st-foot").innerText(), /No work recorded/);
});

test("Multiple real workers remain readable across phone, tablet and desktop layouts", async t => {
  const p = await fixture(t, true);
  await p.emulateMedia({reducedMotion:"reduce"});
  await p.evaluate(now => {
    people.forEach(m => {
      if (m.sector === "engineering" && m.rank === "staff") {
        Object.assign(m, {working:true, name:"Lena " + "A".repeat(55), last_at:now-61});
      } else if (m.rank !== "staff") Object.assign(m, {pending:100, attention:101});
    });
    window.selectMember("coordinator");
  }, now);
  for (const width of [320,390,530,768,1024]) {
    await resize(p, width);
    const result = await p.evaluate(() => {
      const lens = document.querySelector(".st-lens");
      const signals = [...document.querySelectorAll(".st-team-work")];
      const inside = signals.every(el => {
        const parent = el.closest(".st-card").getBoundingClientRect(), b = el.getBoundingClientRect();
        return b.left >= parent.left && b.right <= parent.right && b.bottom <= parent.bottom;
      });
      return {inside, overflow:lens.scrollWidth > lens.clientWidth+1 || document.body.scrollWidth > innerWidth,
        motion:document.querySelector(".st-tree").getAnimations({subtree:true}).length};
    });
    assert.deepEqual(result, {inside:true, overflow:false, motion:0}, String(width));
    assert.match(await p.locator(".st-hub .st-team-work").textContent(), /2 working/);
    assert.match(await p.locator(".st-hub button").getAttribute("aria-label"), /and 1 other/);
  }
  await resize(p, 320);
  await p.getByRole("button", {name:"Show 2 reports for Mika Soren"}).tap();
  await p.locator('[data-member="engineering0"]').tap();
  assert.equal(await p.locator(".st-work").count(), 1);
  assert.equal(await p.locator(".st-team-work").count(), 1);
  assert.equal(await p.locator(".st-work .st-dot").evaluate(el => getComputedStyle(el,"::before").animationName), "none");
});

test("Live links follow real work across folded branches, separate standup, and respect reduced motion", async t=>{
  const p=await fixture(t,true);
  await p.evaluate(now=>{
    const ids=["coordinator","engineering0-staff","marketing1","community5-staff"];
    window.state={enabled:true,active_turns:ids.map((member_id,i)=>({
      member_id,status:"working",lane:i===0 ? "voice" : "work"
    }))};
    for (const m of people) m.working=ids.includes(m.id);
    people.find(m=>m.id==="developers0-staff").last_at=now-400;
    window.selectMember=(id,at=now)=>tree.update(people,id,at,state);
    window.selectMember("coordinator");
  },now);
  const jump=p.locator(".st-now button");
  assert.equal(await jump.count(),4);
  assert.equal(await p.locator(".st-hub .st-work").innerText(),"Standup");
  assert.equal(await p.locator(".st-head.st-live").count(),3);
  assert.equal(await p.locator('.st-head[data-sector=developers]').getAttribute("data-heat"),"2");
  assert.equal(await p.locator('.st-wires .st-flow[data-sector=developers]').count(),0);
  assert.ok(await p.locator(".st-tree").evaluate(el=>el.getAnimations({subtree:true}).length>0));
  await p.emulateMedia({reducedMotion:"reduce"});
  for (const width of [1024,780,530,390,320]) {
    await resize(p,width);
    assert.equal(await p.locator(".st-tree").evaluate(el=>el.getAnimations({subtree:true}).length),0);
    assert.equal(await p.evaluate(()=>document.body.scrollWidth<=innerWidth),true);
  }
  assert.equal(await p.locator('[data-member="community5-staff"]').count(),0);
  await jump.last().tap();
  assert.equal(await p.locator(".st-picked .st-pick").getAttribute("data-member"),"community5-staff");
  await p.evaluate(()=>{state.enabled=false;window.selectMember("coordinator");});
  assert.equal(await jump.count(),1);
  assert.equal(await p.locator(".st-head.st-live,.st-flow").count(),0);
  await p.evaluate(()=>{state.active_turns=[];window.selectMember("coordinator");});
  assert.equal(await p.locator(".st-now button,.st-live,.st-flow,.st-work").count(),0);
});

test("Only completed activity within the last hour colors a quiet branch",async t=>{
  const p=await fixture(t);
  await p.evaluate(now=>{
    people.find(m=>m.id==="marketing1-staff").last_at=now-899;
    people.find(m=>m.id==="engineering0").last_at=now+3601;
    window.selectMember("coordinator");
  },now);
  const heat=sector=>p.locator('.st-head[data-sector="'+sector+'"]').getAttribute("data-heat");
  assert.equal(await heat("engineering"),"0");
  assert.equal(await heat("marketing"),"2");
  await p.evaluate(t=>window.selectMember("coordinator",t),now+1);
  assert.equal(await heat("marketing"),"1");
  await p.evaluate(t=>window.selectMember("coordinator",t),now+2701);
  assert.equal(await heat("marketing"),"0");
  assert.equal(await p.locator(".st-tree").evaluate(el=>el.getAnimations({subtree:true}).length),0);
});

test("An out-of-order 6,000-person chain stays folded and reflects work stopping", async t => {
  const p = await fixture(t);
  await p.evaluate(now => {
    const root = people[0], manager = people[1];
    window.people = [root];
    for (let i=1; i<6000; i++) {
      people.push({...manager, id:String(i), parent_id:people.at(-1).id,
        name:"Member " + i, working:i === 5999, last_at:now - 6000 + i});
    }
    people.reverse();
    window.selectMember(root.id);
  }, now);
  assert.equal(await p.locator(".st-pick").count(), 3);
  assert.equal(await p.locator(".st-hub .st-worker").textContent(), "Member 5999");
  assert.equal(await p.locator(".st-team-work").count(), 3);
  await p.evaluate(() => {
    people[0].working = false;
    window.selectMember("coordinator");
  });
  assert.equal(await p.locator(".st-live,.st-team-work").count(), 0);
  assert.equal(await p.locator(".st-hub .st-team-time").innerText(), "<1m");
});

test("Extra direct reports and deep external selection keep the 6,000-person DOM bounded", async t => {
  const p = await fixture(t);
  const size = await p.evaluate(() => {
    const root = people[0];
    const add = (id, parent_id, rank="manager") => people.push({...root, id, parent_id, rank, name:"Local " + id});
    add("top-staff", root.id, "staff");
    for (let i=1; i<=16; i++) add("layer"+i, i===1 ? root.id : "layer"+(i-1), i===16 ? "staff" : "manager");
    for (let i=0; i<12; i++) add("extra"+i, "layer1");
    for (let i=0; people.length<6000; i++) add("member"+i, i<160 ? "extra"+Math.floor(i/16) : "member"+Math.floor((i-160)/16));
    people.at(-1).name = '<img src="offsite">' + "x".repeat(60);
    people.at(-1).working = true;
    window.selectMember(root.id);
    return document.querySelectorAll(".st-pick").length;
  });
  assert.equal(size, 7);
  assert.equal(await p.locator(".st-team-work").count(), 2);
  assert.equal(await p.locator(".st-tree img").count(), 0);
  assert.equal(await p.locator(".st-hub .st-worker").textContent(), '<img src="offsite">' + "x".repeat(60));
  await p.locator('[data-member="layer1"]').click();
  await p.evaluate(() => window.selectMember("layer16"));
  assert.equal(await p.locator(".st-picked .st-name").innerText(), "Local layer16");
  await p.evaluate(() => window.selectMember(people.at(-1).id));
  await resize(p,320);
  assert.equal(await p.locator(".st-picked img").count(), 0);
  assert.ok(await p.locator(".st-pick").count() <= 81);
  assert.ok(await p.evaluate(() => document.body.scrollWidth <= innerWidth));
  await p.evaluate(() => window.tree.update([], "", 0));
  assert.equal(await p.locator(".st-pick").count(), 0);
  await p.evaluate(() => {
    const host = document.getElementById("host");
    host.hidden = true;
    window.selectMember("layer15");
    host.hidden = false;
  });
  await p.locator('[data-member="layer15"]').waitFor({timeout:2000});
});

test("A same-task hide and reveal updates the selection without a resize notification", async t => {
  const p = await fixture(t, false, false);
  await p.evaluate(() => {
    const host = document.getElementById("host");
    for (let i = 1; i <= 15; i++) people.push({...people[0], id:"layer"+i, name:"Layer "+i,
      parent_id:i === 1 ? people[0].id : "layer"+(i-1), rank:"manager"});
    host.hidden = true;
    window.selectMember("layer15");
    host.hidden = false;
  });
  await p.locator('[data-member="layer15"]').waitFor({timeout:2000});
});
