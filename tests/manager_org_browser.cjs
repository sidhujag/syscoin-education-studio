// Offline fixture. No Studio server or private organization data is used.
const {test} = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const {chromium} = require("playwright-core");

test("a Manager reply opens Organization without forwarding a command", async t => {
  const browser = await chromium.launch({headless:true, executablePath:process.env.CHROME_PATH});
  t.after(() => browser.close());
  const context = await browser.newContext({viewport:{width:390,height:800}});
  const origin = "http://localhost:39777", api = "/api/private/manager";
  const assets = {"/manager/":"manager.html","/manager.js":"manager.js","/manager.css":"manager.css",
    "/syscoin-mark.svg":"syscoin-mark.svg"};
  const data = {conversation:[],commissions:[],preview_reviews:[],desks:[],standup:{counts:{},active:[]}};
  const unexpected = [];
  let posts = 0;
  await context.route("**/*", async route => {
    const request = route.request(), url = new URL(request.url());
    if (url.origin === origin && !url.search) {
      if (assets[url.pathname]) return route.fulfill({path:path.join(__dirname,"../web",assets[url.pathname])});
      if (url.pathname === api+"/session") return route.fulfill({json:{authenticated:true}});
      if (url.pathname === api) return route.fulfill({json:data});
      if (url.pathname === api+"/message" && request.method()==="POST") {
        posts++;
        const {request_id,text} = request.postDataJSON();
        const common = {request_id,status:"done",created_at:new Date().toISOString()};
        const owner = {...common,role:"owner",text};
        const reply = {...common,role:"manager",text:"Open Organization and choose Start.",source:"local",
          links:[{kind:"organization",id:"",label:"Open Organization"},
                 {kind:"organization",id:"other",label:"Unexpected path"}]};
        data.conversation.push(owner,reply);
        return route.fulfill({json:{owner,reply,commissions:[]}});
      }
      if (url.pathname==="/organization/" && request.method()==="GET")
        return route.fulfill({contentType:"text/html",body:"<title>Organization</title>"});
    }
    unexpected.push(request.url());
    return route.abort();
  });
  const page = await context.newPage();
  page.setDefaultTimeout(5000);
  await page.goto(origin+"/manager/");
  await page.fill("#prompt","Start my organization");
  await page.click("#send");
  const link = page.locator("#thread a[href='/organization/']");
  await link.waitFor();
  assert.equal(await link.textContent(),"Open Organization");
  await page.reload();
  await link.waitFor();
  assert.equal(await page.locator("#thread a").count(),1);
  const [destination] = await Promise.all([context.waitForEvent("page",{timeout:5000}), link.click()]);
  await destination.waitForLoadState();
  assert.equal(destination.url(),origin+"/organization/");
  assert.equal(posts,1);
  assert.deepEqual(unexpected,[]);
});
