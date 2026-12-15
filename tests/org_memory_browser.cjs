// node --test tests/org_memory_browser.cjs with playwright-core and optional CHROME_PATH.
// Synthetic owner methods and a disposable page. No Studio service or real notes.
const {test, before, after} = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const {chromium} = require("playwright-core");
const origin = "http://localhost:39528";
let browser;
before(async () => { browser = await chromium.launch({headless: true, executablePath: process.env.CHROME_PATH}); });
after(async () => browser?.close());

async function fixture(t, {width = 1180, viewport = width, selected = ""} = {}) {
  const page = await browser.newPage({viewport: {width: viewport, height: 840}, isMobile: viewport < 600, serviceWorkers: "block"});
  page.setDefaultTimeout(5000);
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  t.after(async () => { await page.close(); assert.deepEqual(errors, []); });
  const files = {"/org-memory.css":"org-memory.css", "/org-memory.js":"org-memory.js", "/dashboard.css":"dashboard.css"};
  await page.context().route("**/*", route => {
    const url = new URL(route.request().url());
    if (url.href === origin + "/organization/") return route.fulfill({contentType:"text/html", body:
      '<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><link rel="stylesheet" href="/dashboard.css">' +
      '<link rel="stylesheet" href="/org-memory.css"><script src="/org-memory.js"></script><main id="host" style="width:'+width+'px;margin:auto"></main>'});
    if (url.origin === origin && files[url.pathname]) return route.fulfill({path:path.join(__dirname,"../web",files[url.pathname])});
    errors.push("Unexpected network request "+url.href);
    return route.abort();
  });
  await page.goto(origin+"/organization/");
  await page.evaluate(selectedId => {
    const members = [
      ["studio", null, "studio", "coordinator", "June Vale", "Studio coordinator"],
      ["assistant", "studio", "studio", "staff", "Nova Rose", "Studio assistant"],
      ["lead", "studio", "engineering", "manager", "Mica Alder", "Engineering lead"],
      ["protocol", "lead", "engineering", "manager", "Flint Rowan", "Protocol manager"],
      ["wallet", "protocol", "engineering", "staff", "Fern Glass", "Wallet specialist"],
      ["design", "protocol", "engineering", "manager", "Briar Kite", "Wallet design manager"],
      ["reader", "design", "engineering", "staff", "River Dale", "Reader advocate"],
      ["other", "protocol", "marketing", "manager", "Hazel Quill", "Editorial lead"],
    ].map(([id,parent_id,sector,rank,name,role]) => ({id,parent_id,sector,rank,name,role,region:"Global"}));
    const rows = [
      {id:1, member_id:"wallet", sector:"engineering", kind:"core", title:"Reader preferences", body:"Show an example before introducing terms.", author:"Owner", source:"Workshop feedback"},
      {id:2, group_id:"protocol", sector:"engineering", kind:"lesson", title:"Wallet labels", body:"Use one example to explain what the network indicator means.", author:"Fern Glass", source:"Lesson review"},
      {id:3, sector:"engineering", kind:"note", title:"Block height", body:"Compare two dated readings before describing a change.", author:"Mica Alder", source:"Network report"},
      {id:4, shared:true, sector:"studio", kind:"note", title:"Examples for everyone", body:"Use plain language.\nCheck the source date.", author:"Owner", source:"Writing guide"},
    ].map(row=>({created_at:1800000000, ...row}));
    const state = window.fixture = {members, rows, selections:[], reads:[], writes:[], clock:1800000001};
    const scopeOf = note => note.shared ? "shared" : note.group_id ? "team" : note.member_id ? "personal" : "sector";
    const config = {
      request: async path => {
        if (!path.startsWith("/organization/notes?")) throw Error("Wrong owner route");
        const params = Object.fromEntries(new URLSearchParams(path.split("?")[1]));
        state.reads.push(params);
        if (state.failRead) throw Error("Simulated outage.");
        const {scope, q, member_id} = params;
        const term = q === "monedero" ? "wallet" : q.toLowerCase();
        const member = state.members.find(m=>m.id===member_id);
        if (params.standup==="1") {
          const rows=state.rows.filter(n=>n.member_id==="coordinator" && scopeOf(n)==="personal" &&
            n.author==="Owner" && n.kind==="lesson" && n.source==="Approved for standup");
          const approved_ids=state.approvedIds || rows.slice(0,5).map(n=>n.id);
          rows.sort((a,b)=>Number(approved_ids.includes(b.id))-Number(approved_ids.includes(a.id)));
          return {items:rows.slice(0,60),approved_ids,more:rows.length>60};
        }
        const items = state.rows.filter(n => scope==="all" || (scopeOf(n)===scope &&
          (scope==="personal" ? n.member_id===member_id : scope==="team" ? n.group_id===member_id :
            scope==="sector" ? n.sector===member?.sector : true)))
          .filter(n=>(n.title+" "+n.body+" "+n.source).toLowerCase().includes(term)).slice(0,60)
          .map(n=>({...n, reason:q ? state.reason || "Matched "+term+" (concept)." : "Newest first."}));
        const search = state.search;
        if (state.pauseRead) { state.pauseRead=false; await new Promise(resolve=>{state.releaseRead=resolve;}); }
        return search ? {items,search} : {items};
      },
      act: async payload => {
        state.writes.push({...payload});
        if (state.pauseWrite) { state.pauseWrite=false; await new Promise(resolve=>{state.releaseWrite=resolve;}); }
        if (state.failWrite) throw Error("Check the latest version.");
        if (payload.action==="withdraw") state.rows=state.rows.filter(n=>n.id!==payload.note_id);
        else {
          const member = state.members.find(m=>m.id===payload.member_id);
          state.rows.unshift({...payload, id:10+state.writes.length, author:"Owner", created_at:state.clock,
            sector:member?.sector || "studio", member_id:payload.scope==="personal"?payload.member_id:"",
            group_id:payload.scope==="team"?payload.member_id:"", shared:payload.scope==="shared"});
        }
      },
      select: id => state.selections.push(id),
    };
    state.attach = () => { state.view = StudioMemory.mount(document.querySelector("#host"), config); };
    state.attach();
    state.view.update(members, selectedId, state.clock);
  }, selected);
  const app = {
    page,
    state: key=>page.evaluate(k=>window.fixture[k],key),
    set: values=>page.evaluate(data=>Object.assign(window.fixture,data)&&null, values),
    guarded: ()=>page.evaluate(()=>!window.dispatchEvent(new Event("beforeunload",{cancelable:true}))),
    async fits() {
      assert.ok(await page.evaluate(() => {
        const host=document.querySelector("#host");
        return host.scrollWidth<=host.clientWidth && document.documentElement.scrollWidth<=innerWidth;
      }));
    },
    async shot(label) {
      if (process.env.ORG_MEMORY_SHOTS) await page.screenshot({path:path.join(process.env.ORG_MEMORY_SHOTS,label+".png"),fullPage:true});
    }
  };
  return app;
}
const button = (root, name) => root.getByRole("button", {name, exact:true});
const editor = page => page.locator(".sm-editor");
const filters = page => page.locator(".sm-filters");
const note = (page,id) => page.locator('[data-note-id="'+id+'"]');
const cards = page => page.locator(".sm-card");
const writes = page => page.evaluate(()=>window.fixture.writes);
const waitText = (page,text) => page.getByText(text,{exact:false}).first().waitFor();

async function asterFixture(t, width=300) {
  const app = await fixture(t,{width,viewport:width+20});
  await app.page.evaluate(() => {
    const f = window.fixture;
    f.members.push({id:"coordinator",name:"Aster Venn",rank:"coordinator",role:"Studio coordinator",sector:"studio"});
    f.view.update(f.members,"",f.clock);
    return f.view.focusMember("coordinator");
  });
  return app;
}

for (const width of [300,1180]) test("approve a personal Aster lesson and review its exact ID at "+width+"px",async t=>{
  const app=await asterFixture(t,width),{page}=app,form=editor(page);
  const approve=form.getByRole("checkbox",{name:"Approve for standup",exact:true});
  await button(page,"Add note").click();
  assert.equal(await approve.count(),0);
  await form.getByLabel("Kind").selectOption("lesson");
  assert.equal(await approve.isChecked(),false);
  await form.getByLabel("Title").fill("Internal reminder");
  await form.getByLabel("What to remember").fill("Describe one concrete next step.");
  await form.getByLabel("Source").fill("Draft source");
  await approve.check();
  assert.ok(await form.getByLabel("Source").isHidden());
  assert.ok(await form.getByText(/Saving will replace your source/).isVisible());
  assert.match(await form.innerText(),/opt in.*Meet.*body.*5.*1,400 characters total.*No links/);
  await approve.press("Enter");
  assert.deepEqual(await writes(page),[]);
  await app.fits(); await app.shot("approve-"+width);
  await button(form,"Save note").click();
  await waitText(page,"Note saved for Aster Venn");
  assert.deepEqual(await writes(page),[{action:"remember",scope:"personal",member_id:"coordinator",kind:"lesson",
    title:"Internal reminder",body:"Describe one concrete next step.",source:"Approved for standup"}]);
  assert.equal(await app.guarded(),false);
  await page.evaluate(()=>{
    const f=window.fixture, approved=f.rows[0];
    f.rows.push({...approved,id:21,author:"Fern Glass"}, {...approved,id:22,kind:"core"},
      {...approved,id:23,member_id:"wallet"}, {...approved,id:24,shared:true}, {...approved,id:25,author:null},
      {...approved,id:26,source:"Approved for standup yesterday"});
  });
  await filters(page).getByLabel("Scope").selectOption("all");
  assert.equal(await page.locator(".sm-approved").count(),1);
  assert.equal(await note(page,11).locator(".sm-approved").innerText(),"Approved for standup · #11");
  await button(page,"Find standup lessons").click();
  assert.deepEqual((await app.state("reads")).at(-1),{scope:"personal",member_id:"coordinator",q:"Approved for standup",standup:"1"});
  assert.equal(await page.locator(".sm-approved").count(),1);
  await app.fits();
  await button(page,"Add note").click();
  await form.getByLabel("Kind").selectOption("lesson");
  assert.equal(await approve.isChecked(),false);
  assert.equal(await form.getByLabel("Source").inputValue(),"");
  await button(form,"Close").click();
  await button(note(page,11),"Withdraw").click();
  await button(note(page,11),"Withdraw note").click();
  assert.deepEqual((await writes(page)).at(-1),{action:"withdraw",note_id:11});
  assert.equal(await page.locator(".sm-approved").count(),0);
});

test("Find standup lessons pins the current Meet selection across refresh and leaves text search independent",async t=>{
  const app=await asterFixture(t),{page}=app;
  await page.evaluate(()=>{
    const f=window.fixture;
    const lesson={scope:"personal",member_id:"coordinator",sector:"studio",kind:"lesson",author:"Owner",
      created_at:f.clock,source:"Approved for standup",title:"Meeting lesson",body:"Example."};
    f.rows=[...Array.from({length:65},(_,i)=>({...lesson,id:200+i,kind:"note",title:"Approved for standup"})),
      ...Array.from({length:65},(_,i)=>({...lesson,id:100-i,body:"x".repeat(1000)})),{...lesson,id:12}];
    f.approvedIds=[100,12];
  });
  await button(page,"Find standup lessons").click();
  assert.equal(await cards(page).count(),60);
  assert.equal(await page.locator(".sm-approved").count(),60);
  assert.deepEqual(await cards(page).evaluateAll(list=>list.slice(0,2).map(n=>n.dataset.noteId)),["100","12"]);
  assert.match(await note(page,12).innerText(),/Included if you enable notes/);
  assert.match(await note(page,99).innerText(),/Outside the current Meet limit/);
  await app.fits();
  await button(page,"Refresh").click();
  assert.equal((await app.state("reads")).at(-1).standup,"1");
  const search=filters(page).getByRole("searchbox");
  await search.fill("Approved for standup");
  await search.press("Enter");
  assert.equal((await app.state("reads")).at(-1).standup,undefined);
  assert.equal(await page.locator(".sm-approved").count(),0);
  assert.ok(await note(page,200).isVisible());
  await button(page,"Find standup lessons").click();
  await filters(page).getByLabel("Scope").selectOption("all");
  assert.equal((await app.state("reads")).at(-1).standup,undefined);
});

test("standup approval is bound to this lesson and cannot follow a changed recipient or stale draft",async t=>{
  const app=await asterFixture(t),{page}=app,form=editor(page);
  const approve=form.getByRole("checkbox"), source=form.getByLabel("Source"), body=form.getByLabel("What to remember");
  await button(page,"Add note").click();
  await form.getByLabel("Kind").selectOption("lesson");
  await form.getByLabel("Title").fill("A lesson");
  await body.fill("Keep the draft.");
  await source.fill("Feedback");
  for (const [label,other,original] of [["Kind","core","lesson"],["Member","wallet","coordinator"],
    ["Share with","team","personal"]]) {
    await approve.check();
    await form.getByLabel(label,{exact:true}).selectOption(other);
    assert.equal(await approve.count(),0);
    assert.ok(await source.isVisible());
    assert.equal(await source.inputValue(),"Feedback");
    await form.getByLabel(label,{exact:true}).selectOption(original);
    assert.equal(await approve.isChecked(),false);
  }
  await source.fill(" Approved for standup ");
  await button(form,"Save note").click();
  await waitText(page,"Use the standup checkbox");
  await source.fill("Feedback");
  await approve.check();
  // A restored form selection without a change event must not use the earlier approval.
  await form.getByLabel("Member",{exact:true}).evaluate(node=>{
    node.value="wallet";
    node.form.requestSubmit();
  });
  await waitText(page,"Check the audience and approval");
  assert.equal(await approve.count(),0);
  assert.deepEqual(await writes(page),[]);
  await form.getByLabel("Member",{exact:true}).selectOption("coordinator");
  assert.equal(await approve.isChecked(),false);
  await approve.check();
  for (const rejected of ["Visit https://example.invalid", "x".repeat(1401)]) {
    await body.fill(rejected);
    await button(form,"Save note").click();
    await waitText(page,"Use up to 1,400 characters");
    assert.equal(await body.inputValue(),rejected);
  }
  await body.fill("A personal lesson.");
  await button(form,"Close").click();
  await page.evaluate(()=>window.fixture.view.focusMember("wallet"));
  await button(page,"Resume draft").click();
  assert.equal(await form.getByLabel("Member",{exact:true}).inputValue(),"coordinator");
  assert.ok(await approve.isChecked());
  await page.evaluate(()=>{
    const f=window.fixture;
    f.members=f.members.filter(m=>m.id!=="coordinator");
    f.view.update(f.members,"wallet",f.clock+1);
  });
  assert.equal(await approve.count(),0);
  assert.ok(await button(form,"Save note").isDisabled());
  await form.evaluate(node=>node.requestSubmit());
  assert.deepEqual(await writes(page),[]);
  await form.getByLabel("Member",{exact:true}).selectOption("wallet");
  await button(form,"Save note").click();
  assert.deepEqual(await writes(page),[{action:"remember",scope:"personal",member_id:"wallet",kind:"lesson",
    title:"A lesson",body:"A personal lesson.",source:"Feedback"}]);
});

for (const [width,viewport] of [[1180,1240],[300,320]]) test("on-device search reports coverage separately from matches at "+width+"px",async t=>{
  const app=await fixture(t,{width,viewport}),{page}=app, search=filters(page).getByRole("searchbox");
  const status=page.locator(".sm-results"), mode=status.locator(".sm-search-mode");
  assert.equal(await mode.count(),0);
  await app.set({search:{mode:"hybrid",total:4,indexed:4,used:false}});
  await button(page,"Refresh").click();
  assert.match(await mode.innerText(),/available on this device/);
  assert.match(await status.innerText(),/4 of 4 notes ready/);
  assert.doesNotMatch(await status.innerText(),/only|Searched/);
  await app.fits();
  await app.set({search:{mode:"hybrid",total:4,indexed:4,used:true},reason:"Similar meaning"});
  await search.fill("wallet"); await search.press("Enter");
  await waitText(page,"Similar meaning");
  assert.equal(await cards(page).count(),1);
  assert.match(await status.innerText(),/1 note · All notes/);
  assert.match(await mode.innerText(),/Searched by meaning on this device/);
  assert.match(await mode.innerText(),/4 of 4 notes ready/);
  assert.equal(await note(page,2).locator(".sm-reason").textContent(),"Similar meaning");
  await app.fits();
  await app.set({search:{mode:"hybrid",total:4,indexed:4,used:false},reason:"Matched wallet."});
  await button(page,"Refresh").click();
  assert.match(await status.innerText(),/Keywords and related ideas only/);
  assert.doesNotMatch(await mode.innerText(),/Searched/);
  assert.equal(await note(page,2).locator(".sm-reason").textContent(),"Matched wallet.");
  await app.fits();
  await app.set({search:{mode:"index",total:1,indexed:0,used:false}});
  await filters(page).getByLabel("Scope").selectOption("shared");
  assert.equal(await cards(page).count(),0);
  assert.match(await mode.innerText(),/On-device search · Keywords and related ideas/);
  assert.doesNotMatch(await status.innerText(),/meaning|ready/);
  await app.fits();
  assert.deepEqual(await page.evaluate(()=>[localStorage.length,sessionStorage.length,document.cookie]),[0,0,""]);
  assert.deepEqual(await writes(page),[]);
});

test("search progress follows scope, clears during edits and rejects stale replies",async t=>{
  const app=await fixture(t,{width:300,viewport:320}),{page}=app, search=filters(page).getByRole("searchbox");
  const status=page.locator(".sm-results"), mode=status.locator(".sm-search-mode");
  await app.set({search:{mode:"building",indexed:2,total:4,used:false}});
  await button(page,"Refresh").click();
  assert.match(await mode.innerText(),/Preparing search by meaning/);
  assert.match(await mode.innerText(),/2 of 4 notes ready/);
  assert.equal(await mode.locator("progress").evaluate(node=>node.position),.5);
  await app.fits();
  await app.set({search:{mode:"building",indexed:2,total:4,used:true},pauseRead:true});
  await search.fill("block");await search.press("Enter");
  await page.waitForFunction(()=>window.fixture.releaseRead);
  assert.equal(await mode.count(),0);
  await app.set({search:{mode:"building",indexed:0,total:1,used:false}});
  await filters(page).getByLabel("Scope").selectOption("shared");
  await page.evaluate(()=>window.fixture.releaseRead());
  assert.match(await mode.innerText(),/0 of 1 note ready/);
  assert.doesNotMatch(await mode.innerText(),/Searched/);
  assert.equal(await cards(page).count(),0);
  await app.fits();
  await app.set({search:{mode:"building",indexed:0,total:1,used:true}});
  await button(page,"Refresh").click();
  assert.match(await mode.innerText(),/Checked the query’s meaning/);
  assert.doesNotMatch(await status.innerText(),/Searched by meaning|ideas only/);
  assert.equal(await cards(page).count(),0);
  await app.fits();
  await app.set({failRead:true});
  await button(page,"Refresh").click();
  assert.equal(await mode.count(),0);
  assert.match(await status.innerText(),/Couldn’t load/);
  await app.set({failRead:false,search:{mode:"unknown",total:4,indexed:3,used:true}});
  await filters(page).getByLabel("Scope").selectOption("all");
  assert.equal(await mode.count(),0);
  assert.equal(await cards(page).count(),1);
  await app.set({search:null});
  await button(page,"Refresh").click();
  assert.equal(await mode.count(),0);
  assert.deepEqual(await writes(page),[]);
});

for (const [width,viewport] of [[1180,1240],[300,320],[300,1180]]) test("contents, attribution and reporting boundaries at "+width+"px in "+viewport+"px viewport", async t => {
  const app=await fixture(t,{width,viewport}), {page}=app;
  assert.equal(await cards(page).count(),4);
  await waitText(page,"Matching notes can go to Codex");
  assert.equal(await note(page,1).locator(".sm-kind").textContent(),"Pinned preference");
  assert.match(await note(page,2).textContent(),/By Fern Glass.*Source · Lesson review/);
  assert.match(await note(page,3).textContent(),/Engineering · 5 members/);
  await note(page,2).locator("summary").click();
  const names=note(page,2).locator(".sm-person");
  await names.first().waitFor();
  assert.deepEqual(await names.allTextContents(),["Flint Rowan","Fern Glass","Briar Kite","River Dale"]);
  await names.nth(1).click();
  assert.deepEqual(await app.state("selections"),["wallet"]);
  await app.fits(); await app.shot("library-"+width+"-"+viewport);
  await button(page,"Add note").click();
  await editor(page).getByLabel("Share with").selectOption("team");
  await editor(page).getByLabel("Manager").selectOption("protocol");
  await editor(page).locator("summary").click();
  await app.fits(); await app.shot("editor-"+width+"-"+viewport);
  assert.deepEqual(await writes(page),[]);
});

test("scope selection, concept search, stale reads and periodic updates stay independent",async t=>{
  const app=await fixture(t,{selected:"wallet"}), {page}=app, view=filters(page);
  assert.deepEqual(await app.state("reads"),[{scope:"personal",q:"",member_id:"wallet"}]);
  await view.getByLabel("Scope").selectOption("team");
  assert.equal(await view.getByLabel("Manager").inputValue(),"protocol");
  assert.equal(await view.getByLabel("Manager").locator("option").count(),6);
  assert.equal(await cards(page).count(),1);
  await view.getByLabel("Scope").selectOption("sector");
  assert.equal(await view.getByLabel("Sector").inputValue(),"engineering");
  await view.getByLabel("Scope").selectOption("shared");
  assert.deepEqual((await app.state("reads")).at(-1),{scope:"shared",q:""});
  await view.getByLabel("Scope").selectOption("all");
  await app.set({pauseRead:true});
  const search=view.getByRole("searchbox");
  await search.fill("Block");await search.press("Enter");
  await page.waitForFunction(()=>Boolean(window.fixture.releaseRead));
  await search.fill("monedero");await search.press("Enter");
  await waitText(page,"Matched wallet");
  await page.evaluate(()=>window.fixture.releaseRead());
  await page.evaluate(()=>window.fixture.view.update(window.fixture.members,"other",window.fixture.clock+10));
  assert.equal(await cards(page).count(),1);
  assert.equal(await note(page,2).locator("h3").textContent(),"Wallet labels");
  assert.equal(await search.inputValue(),"monedero");
  assert.equal(page.url(),origin+"/organization/");
  assert.deepEqual(await page.evaluate(()=>[localStorage.length,sessionStorage.length,document.cookie]),[0,0,""]);
  assert.deepEqual(await writes(page),[]);
});

for (const [scope,target,kind] of [
  ["personal","wallet","core"], ["team","protocol","lesson"], ["sector","wallet","note"], ["shared","","core"]
]) test("saving a "+scope+" note submits only its explicit audience and kind",async t=>{
  const app=await fixture(t,{selected:"wallet",width:300,viewport:320}),{page}=app, form=editor(page);
  await button(page,"Add note").click();
  await form.getByLabel("Share with").selectOption(scope);
  await form.getByLabel("Kind").selectOption(kind);
  assert.equal(await form.getByLabel("Title").getAttribute("maxlength"),"125");
  assert.equal(await form.getByLabel("What to remember").getAttribute("maxlength"),"2500");
  assert.equal(await form.getByLabel("Source").getAttribute("maxlength"),"300");
  await form.getByLabel("Title").fill("  Check dates  ");
  await form.getByLabel("What to remember").fill("  Look for a primary source.  ");
  if(scope==="team")await form.getByLabel("Source").fill(" Examples  ");
  await app.fits();
  assert.ok(await app.guarded());
  await app.set({pauseWrite:true});
  await button(form,"Save note").click();
  await page.waitForFunction(()=>Boolean(window.fixture.releaseWrite));
  assert.ok(await button(form,"Save note").isDisabled());
  await form.evaluate(node=>node.requestSubmit());
  assert.deepEqual(await writes(page),[{action:"remember",scope,member_id:target,kind,title:"Check dates",
    body:"Look for a primary source.",source:scope==="team"?"Examples":""}]);
  await page.evaluate(()=>window.fixture.releaseWrite());
  await waitText(page,"Note saved for");
  await button(page,"Show notes there").click();
  await note(page,11).waitFor();
  assert.equal(await filters(page).getByLabel("Scope").inputValue(),scope);
  assert.equal(await form.getByLabel("What to remember").inputValue(),"");
  assert.equal(await app.guarded(),false);
});

test("draft target survives external navigation and changed readership needs review",async t=>{
  const app=await fixture(t,{selected:"wallet"}),{page}=app,form=editor(page);
  await button(page,"Add note").click();
  await form.getByLabel("Share with").selectOption("team");
  await form.getByLabel("Title").fill("A team practice");
  await form.getByLabel("What to remember").fill("Saved for this group only.");
  await button(form,"Close").click();
  await page.evaluate(()=>window.fixture.view.focusMember("other"));
  assert.equal(await filters(page).getByLabel("Member").inputValue(),"other");
  await button(page,"Resume draft").click();
  assert.equal(await form.getByLabel("Manager").inputValue(),"protocol");
  assert.equal(await form.getByLabel("Title").inputValue(),"A team practice");
  await page.evaluate(()=>{
    const f=window.fixture;
    f.members.find(m=>m.id==="reader").parent_id="lead";
    f.view.update(f.members,"other",f.clock+2);
  });
  assert.ok(await button(form,"Save note").isDisabled());
  await waitText(page,"team changed");
  await button(form,"Confirm updated audience").click();
  assert.ok(await button(form,"Save note").isEnabled());
  await page.evaluate(()=>{
    const f=window.fixture;
    f.members=f.members.filter(m=>m.id!=="protocol");
    f.view.update(f.members,"other",f.clock+3);
  });
  assert.equal(await form.getByLabel("Manager").inputValue(),"");
  assert.ok(await button(form,"Save note").isDisabled());
  page.once("dialog",dialog=>dialog.dismiss());
  await button(form,"Discard").click();
  assert.equal(await form.getByLabel("Title").inputValue(),"A team practice");
  page.once("dialog",dialog=>dialog.accept());
  await button(form,"Discard").click();
  assert.equal(await app.guarded(),false);
  assert.deepEqual(await writes(page),[]);
});

test("a failed save preserves the draft while a committed one survives a read outage",async t=>{
  const app=await fixture(t,{selected:"wallet"}), {page}=app,form=editor(page);
  await button(page,"Add note").click();
  await form.getByLabel("Title").fill("One copy only");
  await form.getByLabel("What to remember").fill("Keep this feedback.");
  await app.set({failWrite:true});
  await button(form,"Save note").click();
  await waitText(page,"Check the latest version.");
  assert.equal(await form.getByLabel("What to remember").inputValue(),"Keep this feedback.");
  await app.set({failWrite:false,failRead:true});
  await button(form,"Save note").click();
  await waitText(page,"Note saved for");
  await waitText(page,"Couldn’t load notes");
  await form.evaluate(node=>node.requestSubmit());
  assert.equal((await writes(page)).length,2);
  assert.equal(await form.getByLabel("What to remember").inputValue(),"");
  assert.equal(await app.guarded(),false);
  await app.set({failRead:false});
  await button(page,"Refresh").click();
  await waitText(page,"One copy only");
});

test("withdraw confirmation is explicit, scoped to the row and not repeatable during or after an outage",async t=>{
  const app=await fixture(t),{page}=app;
  await button(note(page,2),"Withdraw").click();
  await button(note(page,2),"Cancel").click();
  assert.deepEqual(await writes(page),[]);
  await app.set({pauseWrite:true});
  await button(note(page,3),"Withdraw").click();
  await button(note(page,3),"Withdraw note").click();
  await page.waitForFunction(()=>Boolean(window.fixture.releaseWrite));
  assert.ok(await button(note(page,1),"Withdraw").isDisabled());
  assert.ok(await button(note(page,3),"Cancel").isDisabled());
  assert.match(await note(page,3).innerText(),/Withdrawing/);
  await app.set({failRead:true});
  await page.evaluate(()=>window.fixture.releaseWrite());
  await waitText(page,"withdrawn");
  await waitText(page,"Couldn’t load notes");
  assert.deepEqual(await writes(page),[{action:"withdraw",note_id:3}]);
  assert.equal(await cards(page).count(),0);
  await app.set({failRead:false});
  await button(page,"Refresh").click();
  assert.equal(await cards(page).count(),3);
  assert.equal(await note(page,3).count(),0);
});

test("literal private text, inactive members and duplicate IDs stay within the owner panel",async t=>{
  const app=await fixture(t,{width:300,viewport:320}),{page}=app;
  await page.evaluate(()=>{
    const f=window.fixture;
    Object.assign(f.rows[0], {title:"<img src=x>",body:"<script>boom</script>"+"x".repeat(1200),
      source:"https://example.invalid/?name=<i>work</i>",author:"<svg onload=boom>",member_id:"inactive"});
    f.rows.push({...f.rows[0]});
  });
  await button(page,"Refresh").click();
  assert.equal(await cards(page).count(),4);
  assert.equal(await page.locator(".org-memory img,.org-memory script,.org-memory svg,.org-memory a").count(),0);
  assert.match(await note(page,1).textContent(),/You only · Inactive member/);
  await button(note(page,1),"Read more").click();await app.fits();
  await button(note(page,1),"Show less").click();
  await page.evaluate(()=>window.fixture.view.focusMember("inactive"));
  assert.equal(await cards(page).count(),0);
  assert.equal(await filters(page).getByLabel("Member").inputValue(),"");
});

test("owner lock removes private DOM, draft guards and late async responses on remount",async t=>{
  const app=await fixture(t,{selected:"wallet"}),{page}=app;
  await button(page,"Add note").click();
  await editor(page).getByLabel("Title").fill("Private draft");
  await editor(page).getByLabel("What to remember").fill("Private text");
  await app.set({pauseWrite:true, pauseRead:true});
  await button(page,"Save note").click();
  await button(page,"Refresh").click();
  await page.waitForFunction(()=>window.fixture.releaseRead&&window.fixture.releaseWrite);
  assert.ok(await app.guarded());
  await page.evaluate(()=>{
    const f=window.fixture;
    f.view.destroy();
    f.attach();
    f.releaseRead();f.releaseWrite();
  });
  assert.equal(await app.guarded(),false);
  assert.equal(await cards(page).count(),0);
  assert.doesNotMatch(await page.textContent("body"),/Reader preferences|Private draft|Private text|Fern Glass/);
  assert.equal(await editor(page).getByLabel("Title").inputValue(),"");
  await page.evaluate(()=>window.fixture.view.destroy());
  assert.equal(await page.textContent("#host"),"");
});

test("regional team pins show real recall scope and exclude simulated readers",async t=>{
  const app=await fixture(t,{selected:"other",width:300,viewport:320}),{page}=app,form=editor(page);
  await page.evaluate(()=>{
    const state=window.fixture;
    state.members.push({id:"local",name:"Team lead",parent_id:"studio",sector:"community",rank:"manager"},
      {id:"blind",name:"Private reader",parent_id:"local",sector:"community",rank:"staff"});
    state.view.update(state.members,"other",state.clock);
  });
  await button(page,"Add note").click();
  await form.getByLabel("Share with").selectOption("team");
  await form.getByLabel("Manager",{exact:true}).selectOption("local");
  await form.getByLabel("Kind").selectOption("core");
  await waitText(page,"latest pin from the closest team");
  await form.locator(".sm-audience summary").click();
  await waitText(page,"Simulated readers stay separate");
  assert.deepEqual(await form.locator(".sm-audience .sm-person").allTextContents(),["Team lead"]);
  await app.fits();
  await form.getByLabel("Kind").selectOption("lesson");
  assert.equal(await form.getByText(/latest pin/).count(),0);
  assert.deepEqual(await writes(page),[]);
});

test("coordinator team is limited to Studio reporting lines and does not include external sector leads",async t=>{
  const app=await fixture(t,{selected:"assistant"}), {page}=app, form=editor(page);
  await filters(page).getByLabel("Scope").selectOption("team");
  assert.deepEqual((await app.state("reads")).at(-1),{scope:"team",q:"",member_id:"studio"});
  await button(page,"Add note").click();
  assert.equal(await form.getByLabel("Manager").inputValue(),"studio");
  await form.locator("summary").click();
  await form.locator(".sm-person").first().waitFor();
  assert.deepEqual(await form.locator(".sm-person").allTextContents(),["June Vale","Nova Rose"]);
  await form.getByLabel("Share with").selectOption("shared");
  await form.locator("summary").click();
  await form.locator(".sm-person").first().waitFor();
  assert.equal(await form.locator(".sm-person").count(),8);
  assert.deepEqual(await writes(page),[]);
});

test("a failed withdrawal leaves the original note visible with an inline retry",async t=>{
  const app=await fixture(t), {page}=app, row=note(page,1);
  await app.set({failWrite:true});
  await button(row,"Withdraw").click();
  await button(row,"Withdraw note").click();
  await row.getByText("Check the latest version.").waitFor();
  assert.ok(await button(row,"Withdraw note").isEnabled());
  assert.ok(await button(row,"Cancel").isEnabled());
  await button(row,"Cancel").click();
  await app.set({failWrite:false});
  await button(row,"Withdraw").click();
  assert.doesNotMatch(await row.innerText(),/Check the latest/);
  await button(row,"Withdraw note").click();
  await waitText(page,"Note withdrawn");
  assert.equal(await row.count(),0);
});

test("large rosters and 60-note responses keep reader controls lazy and polls quiet",async t=>{
  const app=await fixture(t,{width:300,viewport:320}),{page}=app;
  await page.evaluate(()=>{
    const f=window.fixture;
    while(f.members.length<5000){
      const id="writer-"+f.members.length;
      f.members.push({...f.members[4],id,name:"Writer "+id,role:"A".repeat(100)});
    }
    f.rows=Array.from({length:65},(_,i)=>({...f.rows[3],id:i+1,title:"Note "+(i+1)}));
    f.view.update(f.members,"other",f.clock+10);
  });
  await waitText(page,"Showing up to 60");
  assert.equal(await cards(page).count(),60);
  assert.equal(await page.locator(".sm-person").count(),0);
  await note(page,1).locator("summary").click();
  const readers=note(page,1).locator(".sm-person");
  await readers.first().waitFor();
  assert.equal(await readers.count(),16);
  await button(note(page,1),"Show more names").click();
  assert.equal(await readers.count(),32);
  await page.evaluate(()=>{
    const f=window.fixture;
    for(let n=0;n<5;n++) f.view.update(f.members,"wallet",f.clock+20+n);
  });
  assert.equal((await app.state("reads")).length,2);
  assert.equal(await readers.count(),32);
  await filters(page).getByLabel("Scope").selectOption("personal");
  const member=filters(page).getByLabel("Member");
  assert.equal(await member.locator("option").count(),5001);
  await member.selectOption("writer-4999");
  assert.equal((await app.state("reads")).at(-1).member_id,"writer-4999");
  await app.fits();
});
