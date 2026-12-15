// Optional offline check. With playwright-core and its Chromium available:
// node --test tests/media_art_browser.cjs
const {test} = require("node:test");
const assert = require("node:assert/strict");
const {execFileSync} = require("node:child_process");
const path = require("node:path");
const {chromium} = require("playwright-core");

test("Instagram preview and local approval-gated downloads", async t => {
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
