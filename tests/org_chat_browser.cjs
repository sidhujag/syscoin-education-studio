// The browser uses a disposable SQLite organization through the real handlers.
// No network requests, accounts, organization worker or provider.
const {test,before,after}=require("node:test");
const assert=require("node:assert/strict");
const {spawn}=require("node:child_process");
const {createInterface}=require("node:readline");
const path=require("node:path");
const {chromium}=require("playwright-core");
const origin="http://127.0.0.1:39840";
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(async()=>{await browser?.close();});

async function setup(t,width=1280,initial="team",exchange=false) {
  const proc=spawn(process.env.STUDIO_TEST_PYTHON||"python3",
    ["-B","-c","from tests.test_org_chat import browser_fixture; browser_fixture(exchange="+(exchange?"True":"False")+")"],
    {cwd:path.join(__dirname,".."),stdio:["pipe","pipe","inherit"]});
  const queue=[],errors=[],writes=[];
  createInterface({input:proc.stdout}).on("line",line=>queue.shift()(JSON.parse(line)));
  proc.on("exit",code=>{for (const done of queue.splice(0)) done([500,{error:"Fixture exited "+code}]);});
  const request=(uri,data)=>new Promise(resolve=>{
    queue.push(resolve);
    proc.stdin.write(JSON.stringify([uri,data])+"\n");
  });
  const page=await browser.newPage({viewport:{width,height:width<=500?790:922},isMobile:width<=500,
    hasTouch:width<=500,serviceWorkers:"block"});
  page.setDefaultTimeout(4800);
  page.on("pageerror",e=>errors.push(e.message));
  t.after(async()=>{await page.close();proc.stdin.end();assert.deepEqual(errors,[]);});
  const controls={};
  let authenticated=true;
  await page.route("**/*",async route=>{
    const r=route.request(), u=new URL(r.url());
    if (u.origin!==origin) {errors.push(u.origin);return route.abort();}
    if (u.pathname.endsWith("/session")) return route.fulfill({json:{authenticated}});
    if (u.pathname.endsWith("/logout")) {
      authenticated=false;
      return route.fulfill({json:{ok:true}});
    }
    if (u.pathname.startsWith("/api/private/organization")) {
      const body=r.method()==="POST"?r.postDataJSON():null;
      if (body) writes.push(body);
      const [status,result]=await request(u.pathname+u.search,body);
      if (body?.action==="message"&&controls.drop) {controls.drop=false;return route.abort();}
      if (body?.action==="message"&&controls.hold) await controls.hold;
      if (u.pathname.endsWith("/organization/chat")&&controls.holdRoster) await controls.holdRoster;
      return route.fulfill({json:result,status});
    }
    const file=u.pathname==="/organization/"?"organization.html":u.pathname.slice(1);
    if (/^(?:(?:organization|org-[a-z-]+|attention)\.(?:css|html|js)|syscoin-mark\.svg)$/.test(file))
      return route.fulfill({path:path.resolve(__dirname,"../web",file)});
    errors.push(r.url());return route.abort();
  });
  await page.goto(origin+"/organization/?view="+initial);
  return {page,writes,controls,request};
}

async function checkWidth(p,image) {
  assert.deepEqual(await p.evaluate(()=>[document.body,...document.querySelectorAll(
    ".ch-compose,.ch-layout,.ch-options,.ch-log,.ch-dialog,.ch-tabs,.sections,.ch-head,.ch-choice")]
    .filter(el=>el.clientWidth&&el.scrollWidth>el.clientWidth+1).map(el=>el.className||el.tagName)),[]);
  if (process.env.CHAT_SCREENSHOTS)
    await p.screenshot({path:path.join(process.env.CHAT_SCREENSHOTS,image+".png")});
}
for (const width of [320,390,1280]) {
  test("Message opens the saved conversation, retains drafts and lets the owner observe both sides at "+width,async t=>{
    const {page:p,writes}=await setup(t,width);
    await p.locator(".si-message").click();
    await p.locator(".ch-log").getByText("A decision on the test window.",{exact:false}).waitFor();
    assert.match(p.url(),/thread=dm(%3A|:)coordinator/);
    await checkWidth(p,"direct"+width);
    const box=p.locator(".ch-compose textarea");
    await box.fill("Private draft, not sent");
    if (width<820) await p.locator(".ch-back").click();
    await p.locator('[data-filter="pair"]').click();
    await p.locator('[data-thread="pair:auxpow:protocol"]').click();
    await p.locator(".ch-log").getByText("Yes. I’ll send the results here.").waitFor();
    assert.match(await p.locator(".ch-log").innerText(),/Can we run the check tomorrow/);
    assert.ok(!await box.isVisible());
    await checkWidth(p,"exchange"+width);
    await p.locator(".ch-peers button").first().click();
    await p.getByRole("button",{name:"With manager"}).click();
    await p.locator(".ch-log").getByText("Yes. I’ll send the results here.").waitFor();
    if (width<820) await p.locator(".ch-back").click();
    await p.locator('[data-filter="dm"]').click();
    await p.locator('[data-thread="dm:coordinator"]').click();
    await box.waitFor();
    assert.equal(await box.inputValue(),"Private draft, not sent");
    assert.ok(writes.every(x=>x.action==="chat_seen"));
    await p.click("#lock-owner");
    await p.waitForFunction(()=>!document.getElementById("chats").children.length);
    assert.doesNotMatch(await p.locator("body").textContent(),/Private draft|standup\?/);
  });

  test("Staff from different teams can reply in the same group at "+width,async t=>{
    const {page:p,writes}=await setup(t,width,"chat",true);
    await p.locator('[data-filter="group"]').click();
    await p.locator('[data-thread="group:1"]').click();
    await p.locator(".ch-log").getByText("Check the ChainLock on the block.").waitFor();
    assert.deepEqual(await p.locator(".ch-bubble strong").allTextContents(),["Bina Voss","Anya Reis"]);
    assert.match(await p.locator(".ch-note").innerText(),/Everyone in this group can reply/);
    assert.doesNotMatch(await p.locator(".ch-log").innerText(),/run the check tomorrow/);
    assert.ok(writes.every(w=>w.action==="chat_seen"));
    await checkWidth(p,"staff"+width);
  });

  test("Create, post to and enlarge a group while stopped at "+width,async t=>{
    const {page:p,writes}=await setup(t,width,"chat");
    await p.getByRole("button",{name:"New group"}).click();
    await p.getByLabel("Group name").fill("Release review");
    await p.getByLabel("Include team of Mika Soren").check();
    await p.getByLabel("Romi Tejada",{exact:true}).check();
    await checkWidth(p,"group"+width);
    await p.getByRole("button",{name:"Create group"}).click();
    const box=p.locator(".ch-compose textarea");
    await box.fill("Which checks still need an owner?");
    await p.getByRole("button",{name:"Send",exact:true}).click();
    await p.locator(".ch-bubble").waitFor();
    await p.reload();
    await p.locator(".ch-bubble").waitFor();
    await p.getByRole("button",{name:"Members",exact:true}).click();
    await p.getByLabel("Suki Verne",{exact:true}).check();
    await p.getByRole("button",{name:"Add members"}).click();
    await p.locator(".ch-dialog").waitFor({state:"hidden"});
    assert.deepEqual(writes.map(w=>w.action),["create_group","group_message","add_group"]);
    assert.deepEqual(writes[0].teams,["engineering"]);
    assert.deepEqual(writes[0].members,["marketing"]);
    assert.match(await p.locator(".ch-note").innerText(),/stopped/);
    await checkWidth(p,"room"+width);
    await p.getByRole("button",{name:"Members",exact:true}).click();
    await p.getByRole("button",{name:"Remove",exact:true}).click();
    await p.getByLabel("Include team of Mika Soren").check();
    await p.getByRole("button",{name:"Remove members"}).click();
    await p.locator(".ch-dialog").waitFor({state:"hidden"});
    await p.reload();
    await p.locator(".ch-who").getByText("2 members",{exact:false}).waitFor();
    assert.equal(writes.at(-1).action,"remove_group");
    assert.equal(await p.locator(".ch-bubble p").textContent(),"Which checks still need an owner?");
  });
}

test("Rapid membership edits cannot reuse the roster from before the last save",async t=>{
  const {page:p,controls,writes}=await setup(t,320,"chat&thread=group:1",true);
  const members=p.getByRole("button",{name:"Members",exact:true});
  await members.click();
  await p.getByLabel("Suki Verne",{exact:true}).check();
  let resume;
  controls.holdRoster=new Promise(resolve=>{resume=resolve;});
  try {
    await p.getByRole("button",{name:"Add members"}).click();
    await p.locator(".ch-dialog").waitFor({state:"hidden"});
    await p.getByText("Updating members…",{exact:true}).waitFor();
    assert.equal(await members.isVisible(),false);
    assert.equal(await p.locator(".ch-compose textarea").isVisible(),false);
  } finally {
    resume();
  }
  await members.click();
  await p.getByRole("button",{name:"Remove",exact:true}).click();
  await p.getByLabel("Suki Verne",{exact:true}).check();
  await p.getByRole("button",{name:"Remove members"}).click();
  await p.locator(".ch-dialog").waitFor({state:"hidden"});
  await p.locator(".ch-who").getByText("2 members",{exact:false}).waitFor();
  assert.deepEqual(writes.filter(w=>w.action.endsWith("_group")).map(w=>w.revision),[1,2]);
});

test("Lost receipt reuses the ID and a newer draft survives in-flight acknowledgement",async t=>{
  const {page:p,controls,writes}=await setup(t,1240,"chat&thread=dm:coordinator");
  const box=p.locator(".ch-compose textarea");
  controls.drop=true;
  await box.fill("Same message once");
  await box.press("Enter");
  await p.locator(".ch-error:visible").first().waitFor();
  let release;
  controls.hold=new Promise(resolve=>{release=resolve;});
  await box.press("Enter");
  await p.getByText("Sending…",{exact:true}).waitFor();
  await box.fill("My next question");
  release();
  await p.getByRole("button",{name:"Send",exact:true}).waitFor();
  assert.equal(await box.inputValue(),"My next question");
  const sent=writes.filter(x=>x.action==="message");
  assert.equal(sent.length,2);
  assert.equal(sent[0].request_id,sent[1].request_id);
  assert.equal(await p.locator(".ch-bubble").filter({hasText:"Same message once"}).count(),1);
});
