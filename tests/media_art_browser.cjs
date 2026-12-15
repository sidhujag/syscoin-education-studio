// Optional offline check. With playwright-core and its Chromium available:
// node --test tests/media_art_browser.cjs
const {test} = require("node:test");
const assert = require("node:assert/strict");
const {execFileSync} = require("node:child_process");
const path = require("node:path");
const {chromium} = require("playwright-core");

async function canvasPage(t) {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const page = await browser.newPage();
  const errors = [], downloads = [];
  page.on("pageerror", e => errors.push(e.message));
  page.on("download", file => downloads.push(file.suggestedFilename()));
  await page.route("**/*", route => {
    const url = new URL(route.request().url());
    if (url.origin === "http://localhost:8000") {
      if (url.pathname === "/") return route.fulfill({
        contentType: "text/html; charset=utf-8",
        headers: {"Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'"},
        body: '<!doctype html><link rel="stylesheet" href="/outreach.css"><link rel="stylesheet" href="/media-art.css">' +
          '<script defer src="/media-art.js"></script><main class="shell"></main>',
      });
      if (["/outreach.css","/media-art.css","/media-art.js","/syscoin-mark.svg","/zksys-mark.svg"].includes(url.pathname)) {
        return route.fulfill({path: path.join(__dirname,"../web",url.pathname)});
      }
    }
    errors.push(url.href);
    return route.abort();
  });
  await page.goto("http://localhost:8000/");
  return {page,errors,downloads};
}

test("Instagram preview and local approval-gated downloads", async t => {
  const {page, errors, downloads} = await canvasPage(t);
  const mount = async (status, fresh) => {
    await page.evaluate(({status, fresh}) => {
      const campaign = {
        status: "review", sources: [{id:"data",title:"Data availability"},{id:"core",title:"Core"}],
        evidence: [{id:"a",source_id:"data"},{id:"b",source_id:"core"}],
      };
      const slides = ["Can a hash recover a file?", "What does zkSYS publish?", "W".repeat(55)].map((title,i) => ({
        title, body: i === 2 ? "W".repeat(170) : "A reader can recompute the digest from a copy of the bytes.",
        evidence_ids: i ? ["a","b"] : ["a"],
      }));
      const piece = {channel:"instagram",status,slides,title:slides[0].title,text:"Approved caption · AI-assisted"};
      window.StudioMediaArt.mount(document.querySelector("main"),piece,{
        campaign, canExport: status === "approved", verifyExport: async () => fresh,
      });
    },{status, fresh});
    await page.locator(".ma-preview").waitFor();
  };
  await mount("review", true);
  for (const selector of [".ma-zip",".ma-png"]) assert.ok(await page.locator(selector).isDisabled());
  for (const width of [320,390,768,1140]) {
    await page.setViewportSize({width,height:800});
    assert.ok(await page.evaluate(() => document.body.scrollWidth <= innerWidth));
  }
  await mount("approved", false);
  await page.locator(".ma-png").click();
  await page.getByText(/confirm approval/).waitFor();
  assert.equal(downloads.length,0);
  await mount("approved", true);
  await page.getByRole("button",{name:"Next slide"}).click();
  assert.equal(await page.locator(".ma-count").innerText(),"Slide 2 of 3");
  assert.equal(await page.locator(".ma-source").count(),2);
  const save = async selector => {
    const [file] = await Promise.all([page.waitForEvent("download"),page.locator(selector).click()]);
    return file.path();
  };
  const png = await save(".ma-png"), archive = await save(".ma-zip");
  execFileSync("python3",["-c",`
import struct, sys, zipfile
with zipfile.ZipFile(sys.argv[1]) as bundle:
    assert bundle.namelist() == ["01.png", "02.png", "03.png", "caption.txt"]
    assert bundle.testzip() is None
    assert bundle.read("caption.txt").decode() == "Approved caption · AI-assisted"
    assert bundle.read("02.png") == open(sys.argv[2], "rb").read()
    for name in bundle.namelist()[:3]:
        image = bundle.read(name)
        assert image[:8] == bytes.fromhex("89504e470d0a1a0a")
        assert struct.unpack(">2I", image[16:24]) == (1080, 1350)
`,archive,png]);
  assert.deepEqual(errors,[]);
});

test("mining examples use the same scale for both targets and leave unrelated numbers alone", async t => {
  const {page, errors, downloads} = await canvasPage(t);
  await page.setViewportSize({width: 320,height: 820});
  const source = "Syscoin merge mining checks the parent hash against the child target";
  const mount = async (example, trial, body, sourceId = "auxpow-target") => {
    await page.evaluate(({example,trial,body,sourceId,source}) => {
      const campaign = {
        status:"review", sources:[{id:sourceId,title:source},{id:"bitcoin-mining",title:"Bitcoin mining, pool shares and payouts"}],
        evidence:[{id:"a",source_id:sourceId},{id:"b",source_id:"bitcoin-mining"}]
      };
      const slides = [
        ["Two chains", "One miner can use the same work for Syscoin and Bitcoin through merge mining."],
        ["Try a hash of 25",example],
        [trial,body],
      ].map(([title,body]) => ({title,body,evidence_ids:["a","b"]}));
      window.StudioMediaArt.mount(document.querySelector("main"),
        {channel:"instagram",title:"Mining",status:"review",slides,text:"Local sample"}, {campaign,canExport:false});
    }, {example,trial,body,sourceId,source});
    await page.locator(".ma-preview canvas").waitFor();
  };
  await page.evaluate(() => {
    const proto = CanvasRenderingContext2D.prototype;
    const text = proto.fillText, rect = proto.fillRect;
    proto.fillText = function(word,...rest) {
      (this.canvas.labels ||= []).push(word);
      return text.call(this,word,...rest);
    };
    proto.fillRect = function(x,y,w,h) {
      if (h === 24) (this.canvas.rulers ||= []).push(w);
      return rect.call(this,x,y,w,h);
    };
  });
  const read = async i => {
    await page.locator(".ma-thumb").nth(i).click();
    return page.locator(".ma-preview canvas").evaluate(c => ({
      label:c.getAttribute("aria-label"), words:c.labels, width:c.width, rulers:c.rulers,
      overflow:document.documentElement.scrollWidth > innerWidth
    }));
  };
  const example = "Suppose Bitcoin requires 10 or less and Syscoin allows 40 or less.";
  await mount(example, "25 clears just one limit", "Only the Syscoin target is met.");
  assert.ok((await read(0)).words.includes("One hash"));
  const question = await read(1), result = await read(2);
  for (const frame of [question,result]) {
    assert.equal(frame.overflow,false);
    assert.equal(frame.width,1080);
    const [sysRange,sysLimit,btcRange,btcLimit] = frame.rulers;
    assert.equal(sysRange,btcRange);
    assert.equal(sysLimit,sysRange);
    assert.equal(sysLimit,4*btcLimit);
    for (const word of ["HASH 25","Syscoin","40","Bitcoin","10",source]) assert.ok(frame.words.includes(word),word);
  }
  assert.doesNotMatch(question.label,/within limit/);
  assert.match(result.label,/Syscoin limit 40 \(within limit\).*Bitcoin limit 10 \(too high\)/);
  await mount(example,"Now try 10","It meets both limits.");
  const boundary = await read(2);
  assert.equal(boundary.label.match(/within limit/g).length,2);
  assert.deepEqual(boundary.rulers,result.rulers);
  await mount("Imagine Syscoin accepts 12 or less and Bitcoin requires 25 or less.",
    "25 clears one target","The Bitcoin target is met.");
  assert.match((await read(2)).label,/Syscoin limit 12 \(too high\).*Bitcoin limit 25 \(within limit\)/);
  await mount(example,"Now try 41","It meets neither limit.");
  assert.equal((await read(2)).label.match(/too high/g).length,2);
  for (const args of [
    [example,"Hash length","A hash of 64 hexadecimal characters represents a 32-byte digest."],
    [example,"25 clears one target","Only the Bitcoin target is met."],
    [example,"Hash of 41","Both targets are met."],
    [example,"Now try 5","Check the wallet for a 5 BTC payment."],
    [example,"Now try 10","The release is v2.10."],
    [example,"Hash of 5.12","Fractional values are not trial hashes."],
    [example,"Try a hash of 6","A different hash of 7 is also supplied."],
    [example,"25 meets both targets","This claim contradicts the limits."],
    [example,"Try a hash of 20","Only one source.","unrelated"],
    ["Syscoin requires 40 or less and Bitcoin requires 10 or less.","Try a hash of 20","No example cue."],
    ["Imagine Syscoin requires 40 or less.","Try a hash of 20","No Bitcoin target."],
  ]) {
    await mount(...args);
    if (!args[3] && args[0] === example) assert.deepEqual((await read(1)).rulers,question.rulers);
    const fallback = await read(2);
    assert.equal(fallback.words.includes("LIMIT"),false,args[1]);
    assert.doesNotMatch(fallback.label,/Example hash/);
  }
  assert.ok(await page.locator(".ma-zip").isDisabled());
  assert.deepEqual(downloads,[]);
  assert.deepEqual(errors,[]);
});
