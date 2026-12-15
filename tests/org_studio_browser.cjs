// Owner navigation and receipt handling with no socket, audio, or provider.
const {test,before,after}=require("node:test");
const assert=require("node:assert/strict");
const path=require("node:path");
const {chromium}=require("playwright-core");

const origin="http://127.0.0.1:39840";
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(async()=>{await browser?.close();});
const now=1800000000;
const source={id:"b".repeat(32), title:"What do Bitcoin miners contribute to Syscoin?",version:"4".repeat(64),at:now-1200};
function member(id,name,role) {
  return {id,name,role,parent_id:id==="coordinator"?null:"coordinator",sector:id==="coordinator"?"studio":id,
          rank:id==="coordinator"?"coordinator":"manager",working:false,region:"Global",pending:0,attention:0};
}
function work(id,member_id,name,title) {
  return {id,member_id,name,title,version:1,current:1,created_at:now-180,kind:"brief",
          body:id===1?"Syscoin checks the parent header against its own difficulty target.":
            "One mining attempt can secure two networks. Each checks the work for itself."};
}
function card() {
  return {project_id:7,track:"joint",phase:"owner",status:"done",revision:17,updated_at:now-60,
    title:"One hash, two networks", body:"Give new miners an accurate explanation of merged mining.",
    last_author:"coordinator",update_text:"Mika verified the two target checks. Romi’s draft keeps the distinction clear.",
    work:{engineering:work(1,"engineering","Mika Soren","How Core checks the work"),
          marketing:work(2,"marketing","Romi Tejada","A short explanation for miners")},source};
}
async function pageFor(t,{width=1280,height=922,query="",empty=false,unavailable=false,drop=false,direction=false}={}) {
  const p=await browser.newPage({viewport:{width,height},isMobile:width<=500,hasTouch:width<=500,serviceWorkers:"block"});
  p.setDefaultTimeout(3500);
  const members=[member("coordinator","Aster Venn","Studio coordinator"),member("marketing","Romi Tejada","Marketing lead"),
                 member("engineering","Mika Soren","Engineering manager")];
  const data={now,members,metrics:{decisions:0},charter:[],provider:"codex",config:{version:1,enabled:false},
    decisions:[],activity:[],usage:{calls:0,input_tokens:0,output_tokens:0}};
  if (direction) Object.assign(data,{
    funding:{earning:["Earn through work you choose."],review:"Review the costs.",managers:"Help contributors.",
      uses:{engineering:"Servers.",developers:"Apps.",community:"Local guides.",marketing:"Tools."}},
    purpose:"Build public goods.",charter:Array.from({length:11},(_,i)=>"Point "+(i+1)+". A real outcome."),
    config:{...data.config,staffing:true,testnet:false,budget:6,goal:"Help newcomers test a wallet."},
    markets:{platforms:[["Local communities","微信 WeChat · Bilibili"]],email_policy:"Choose an individual inbox.",
      outreach:["Check local use."],fieldwork:["Regional simulation."],service_scope:"Studio host connection.",
      coverage:{email:{total:42,linked:5,personal:0,choosing:40,needs_manager:1,proposed:1,attention:0,unassigned:0},
                services:{email:5,x:2,reddit:1,attention:1},
                marketing:{total:10,email:1,x:0,reddit:0,attention:0}}}
  });
  const board={at:now,heads:{engineering:"engineering",marketing:"marketing"},counts:empty?{}:{owner:1},
    items:empty?[]:[card()],signals:{
      outreach:{active:0,review:1},research:{fresh:20,total:20},jobs:{running:0,queued:0},inbox:{open:11,unread:8,activity:153},
      desks:{enabled:0,standby:0,paused:2},testnet:{status:"observed",summary:"Both testnet directions show unpaused flags."},
      operator:{reported:0,missing:3,old:0,unknown:["sequencer"],observed_at:{sequencer:now,bridge:null,validators:null,servers:null}}
    }};
  const errors=[],writes=[];
  let authorized=true;
  p.on("pageerror",e=>errors.push(e.message));
  t.after(async()=>{await p.close();assert.deepEqual(errors,[]);});
  await p.route("**/*",route=>{
    const req=route.request(),u=new URL(req.url()),key=u.pathname.split("/").at(-1);
    const reply=json=>route.fulfill({json});
    if(u.origin===origin) {
      if(req.method()==="POST") {
        if(key==="logout"){ authorized=false; return reply({ok:true}); }
        if(key==="organization") {
          const command=req.postDataJSON();
          writes.push(command);
          if(drop&&writes.length===1) return route.abort();
          if(command.action==="review_brief" && command.revision!==board.items[0].revision)
            return route.fulfill({status:409,json:{error:"This brief has changed. Review the latest handoff first."}});
          return reply({ok:true,project_id:7});
        }
      }
      if(req.method()==="GET") {
        if(key==="session") return reply({authenticated:authorized});
        if(key==="organization") return reply(data);
        if(key==="studio") return reply(board);
        if(key==="handoff") {
          const item=board.items.find(r=>r.project_id===Number(u.searchParams.get("project_id")));
          if(!item || item.issue || item.phase!=="accepted" || item.revision!==Number(u.searchParams.get("revision")))
            return route.fulfill({status:409,json:{error:"Review the current evidence."}});
          return reply({project_id:item.project_id,revision:item.revision,scope:"Local",review:{},work:item.work});
        }
        if(key==="sources") {
          if(u.searchParams.has("run_id")) return reply({items:unavailable?[]:[source]});
          return reply(u.searchParams.has("before")?{items:[source]}:{items:[],next_before:48});
        }
        if(key==="work") return reply({items:[...Object.values(card().work).filter(item=>item.id===Number(u.searchParams.get("history")))]});
        if(key==="projects") return reply({items:[{updates:[{name:"Aster Venn",kind:"update",created_at:now,body:"Reviewed the second version."}]}]});
        const file=u.pathname==="/organization/"?"organization.html":u.pathname==="/outreach/"?"outreach.html":u.pathname.slice(1);
        if (/^(?:(?:organization|org-[a-z-]+|attention|outreach|media-art)\.(?:css|html|js)|syscoin-mark\.svg)$/.test(file))
          return route.fulfill({path:path.resolve(__dirname,"../web",file)});
      }
    }
    errors.push(req.method()+" "+req.url());
    return route.abort();
  });
  await p.goto(origin+"/organization/?view=studio"+query);
  await p.locator(".ad-side .ad-operator").waitFor();
  return {p,writes,board,data};
}
async function widthOK(p) {
  const tooWide=await p.evaluate(()=>[...document.querySelectorAll("body,.sections,.ad-dialog,.ad-card,button,.ad-main,.ad-side")]
    .filter(n=>n.clientWidth && n.scrollWidth>n.clientWidth+1).map(n=>n.className||n.id||n.textContent.slice(0,26)));
  assert.deepEqual(tooWide,[]);
}
function btn(p,name) { return p.getByRole("button",{name,exact:true}); }
async function capture(p,name) {
  if (process.env.STUDIO_TEST_SCREENSHOTS) await p.screenshot({path:path.join(process.env.STUDIO_TEST_SCREENSHOTS,name+".png"),fullPage:true});
}

for(const width of [320,390,620,1280])test("owner overview "+width+"px keeps private work local",async t=>{
  const {p,writes}=await pageFor(t,{width,height:width===320?465:935});
  assert.match(await p.locator("#running").innerText(),/Start|stopped/);
  await widthOK(p);
  await capture(p,"desk-"+width);
  await p.locator(".ad-operator summary").click();
  assert.match(await p.locator(".ad-operator").innerText(),/Sequencer.*Unknown/);
  await p.locator(".ad-card").getByRole("button",{name:"History"}).click();
  await p.getByText("Reviewed the second version.").waitFor();
  await btn(p,"Close").click();
  await btn(p,"Review outcome").click();
  await p.getByText(/One mining attempt/).waitFor();
  await p.getByText(/Syscoin checks the parent/).waitFor();
  await widthOK(p);
  await capture(p,"review-"+width);
  assert.deepEqual(writes,[]);
  await btn(p,"Accept locally").click();
  await p.getByText("Accepted for local use.").waitFor();
  assert.equal(writes.length,1);
  assert.deepEqual([writes[0].action,writes[0].project_id,writes[0].revision,writes[0].decision],["review_brief",7,17,"accept"]);
  await btn(p,"Lock").click();
  await p.locator("#gate").waitFor();
  assert.equal(await p.locator("#studio-overview").textContent(),"");
});
test("selected source and lost POST never turn Enter or retry into a second request",async t=>{
  const {p,writes}=await pageFor(t,{width:390,query:"&source="+source.id,drop:true});
  const goal=p.getByLabel("Outcome");
  await p.getByText("Checked source",{exact:true}).waitFor();
  assert.equal(await p.getByRole("dialog").getByLabel("Title",{exact:true}).inputValue(),source.title);
  await goal.fill("Explain the two targets in a short script.");
  await p.getByRole("dialog").getByLabel("Title",{exact:true}).press("Enter");
  await capture(p,"composer-390");
  assert.equal(writes.length,0);
  await btn(p,"Save brief").click();
  await p.getByText(/Repeat the same request/).waitFor();
  await btn(p,"Save brief").click();
  await p.getByText(/Saved brief #7/).waitFor();
  assert.equal(writes.length,2);
  assert.deepEqual(writes[0],writes[1]);
  assert.equal(writes[0].source_id,source.id);
  assert.equal(writes[0].source_version,source.version);
  assert.equal(writes[0].action,"brief");
});
test("explicit unavailable link never substitutes a different answer",async t=>{
  const {p,writes}=await pageFor(t,{query:"&source="+source.id,unavailable:true});
  await p.getByText(/unavailable for team use/).waitFor();
  assert.ok(await btn(p,"Save brief").isDisabled());
  await btn(p,"Choose another").click();
  await btn(p,"Older").click();
  await btn(p,source.title).click();
  await p.getByLabel("Outcome").fill("Produce a plain-language explanation.");
  await btn(p,"Save brief").click();
  await p.getByText(/Saved brief/).waitFor();
  assert.equal(writes[0].source_id,source.id);
});
test("newer review elsewhere cannot be silently accepted",async t=>{
  const {p,writes,board}=await pageFor(t);
  await btn(p,"Review outcome").click();
  await p.getByText(/One mining attempt/).waitFor();
  board.items[0].revision=22;
  await btn(p,"Accept locally").click();
  await p.getByText(/This brief has changed/).waitFor();
  assert.equal(writes[0].revision,17);
  assert.ok(await p.locator(".ad-dialog").isVisible());
});
test("brief instructions stay intact while data refreshes",async t=>{
  const {p,board,writes}=await pageFor(t,{width:320,height:520,empty:true});
  await btn(p,"Brief Aster").click();
  await p.getByRole("dialog").getByLabel("Title",{exact:true}).fill("Testnet readiness");
  await p.getByLabel("Outcome").fill("Give me the latest verified readings.");
  await p.getByRole("dialog").getByLabel("Team",{exact:true}).selectOption("engineering");
  board.signals.inbox.open=5;
  await p.evaluate(()=>document.dispatchEvent(new Event("visibilitychange")));
  await p.getByText("5 open · 8 unread",{exact:true}).waitFor({state:"attached"});
  await widthOK(p);
  await btn(p,"Save brief").click();
  await p.getByText(/Saved brief/).waitFor();
  assert.equal(writes.length,1);
  assert.equal(writes[0].track,"engineering");
  assert.equal(writes[0].body,"Give me the latest verified readings.");
});

test("accepted briefs can be saved locally and a later hold blocks another copy",async t=>{
  const {p,board,writes}=await pageFor(t,{width:320,height:600});
  const item=board.items[0];
  const outreach=p.getByRole("link",{name:"Open source in Outreach"});
  assert.equal(await outreach.count(),0);
  assert.equal(await btn(p,"Save handoff").count(),0);
  item.phase="accepted";
  board.counts={accepted:1};
  await p.locator(".ad-toggle button").last().click();
  const save=btn(p,"Save handoff");
  await p.getByText("Accepted locally",{exact:true}).waitFor();
  if(!await save.isVisible()) await p.locator(".ad-card summary").click();
  assert.equal(await outreach.getAttribute("href"),"/outreach/?run="+source.id+"&set=new");
  await widthOK(p);
  const next=p.waitForEvent("download");
  await save.click();
  const file=await next;
  assert.equal(file.suggestedFilename(),"studio-brief-7-review-17.json");
  const packet=JSON.parse(await require("node:fs/promises").readFile(await file.path(),"utf8"));
  assert.equal(packet.work.engineering.id,1);
  assert.equal(packet.work.marketing.id,2);
  const later=[];
  p.on("download",d=>later.push(d));
  item.issue="source";
  await save.click();
  await p.getByText(/Couldn’t save this revision/).waitFor();
  await widthOK(p);
  assert.equal(later.length,0);
  assert.deepEqual(writes,[]);
});

async function acceptedBrief(t,width=390) {
  const app=await pageFor(t,{width,height:700}),{p,board}=app;
  board.items[0].phase="accepted";
  board.counts={accepted:1};
  await p.locator(".ad-toggle button").last().click();
  await p.getByText("Accepted locally",{exact:true}).waitFor();
  const save=btn(p,"Save handoff");
  if (!await save.isVisible()) await p.locator(".ad-card summary").click();
  return {...app,save,item:board.items[0]};
}
async function refreshHistory(p) {
  const next=p.waitForResponse(r=>r.url().includes("/organization/studio?history=1"));
  await p.evaluate(()=>document.dispatchEvent(new Event("visibilitychange")));
  await (await next).finished();
  await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
}

function releasePreview() {
  return {project_id:7,revision:17,run_id:source.id,version:"receipt-1",author:"Romi Tejada",
    edition_id:"",approved_at:0,publish_after:0,
    work:{title:"How miners check a header",kind:"storyboard",version:1,
      body:"Two networks can check the same work.",story:{frames:[{scene:"Block header",caption:"Check the target."}]},
      sources:[{title:"Header validation",url:"https://syscoin.org/headers"}]}};
}

for (const width of [320,1280]) test("edition approval previews only public fields and recovers a lost receipt at "+width+"px",async t=>{
  const {p,item,writes}=await acceptedBrief(t,width);
  const preview=releasePreview(), approved="d".repeat(32), receipts=[], reads=[];
  const start=btn(p,"Draft from accepted revision"), approve=btn(p,"Approve for Outreach");
  const dialog=p.locator(".ad-dialog"), link=dialog.getByRole("link",{name:"Open edition in Outreach"});
  await p.route(origin+"/api/private/organization/edition**",route=>{
    const req=route.request(), url=new URL(req.url());
    if (req.method()==="GET") {
      reads.push(url.search);
      return route.fulfill({json:{...preview,private_feedback:"Never put this in the preview."}});
    }
    const command=req.postDataJSON();
    receipts.push(command);
    if (command.action==="approve") {
      Object.assign(preview,{edition_id:approved,approved_at:now,publish_after:command.publish_after,version:"receipt-2"});
      if (receipts.length===1) return route.abort();
    } else Object.assign(preview,{edition_id:"",approved_at:0,publish_after:0,version:"receipt-3"});
    return route.fulfill({json:preview});
  });
  await start.click();
  await approve.waitFor();
  assert.deepEqual(reads,["?project_id=7&revision=17"]);
  const text=await dialog.innerText(), publicText=await dialog.locator(".ad-edition").innerText();
  assert.match(text,/Romi Tejada · v1/);
  for (const title of [preview.work.title,preview.work.body,"Block header","Check the target.","https://syscoin.org/headers"])
    assert.ok(publicText.includes(title));
  assert.ok(!publicText.includes(preview.author));
  for (const hidden of [item.body,item.update_text,item.work.engineering.title,"Never put this in the preview."])
    assert.ok(!text.includes(hidden));
  assert.ok(await approve.isDisabled());
  assert.equal(await link.count(),0);
  const check=dialog.getByRole("checkbox"), date="2031-03-15T12:45";
  await dialog.locator("input[type=datetime-local]").fill(date);
  await check.check();
  await check.press("Enter");
  assert.deepEqual(receipts,[]);
  await widthOK(p);
  await approve.click();
  await btn(p,"Retry decision").click();
  await link.waitFor();
  assert.deepEqual(receipts[0],receipts[1]);
  assert.match(receipts[0].request_id,/^[0-9a-f-]{36}$/);
  assert.deepEqual(receipts[0],{action:"approve",project_id:7,revision:17,version:"receipt-1",request_id:receipts[0].request_id,
    publish_after:await p.evaluate(value=>new Date(value).getTime()/1000,date)});
  assert.equal(await link.getAttribute("href"),"/outreach/?run="+source.id+"&set=new&edition="+approved);
  assert.match(await dialog.innerText(),/Review reminder/);
  await widthOK(p);
  await btn(p,"Withdraw approval").click();
  assert.equal(receipts.length,2);
  await btn(p,"Confirm withdrawal").click();
  await approve.waitFor();
  assert.equal(await link.count(),0);
  assert.ok(await approve.isDisabled());
  assert.ok(!await check.isChecked());
  assert.notEqual(receipts[2].request_id,receipts[1].request_id);
  assert.deepEqual(receipts[2],{action:"withdraw",project_id:7,revision:17,version:"receipt-2",request_id:receipts[2].request_id});
  assert.deepEqual(writes,[]);
});

test("edition clearance cannot survive a revised brief, changed approval token or different research",async t=>{
  const {p,item,writes}=await acceptedBrief(t);
  const preview=releasePreview(), posts=[];
  await p.route(origin+"/api/private/organization/edition**",route=>{
    if(route.request().method()==="GET") return route.fulfill({json:preview});
    posts.push(route.request().postDataJSON());
    return route.fulfill({status:409,json:{error:"This approval has changed."}});
  });
  const dialog=p.locator(".ad-dialog");
  await btn(p,"Draft from accepted revision").click();
  await dialog.getByRole("checkbox").check();
  await btn(p,"Approve for Outreach").click();
  await btn(p,"Reload preview").waitFor();
  assert.equal(posts[0].publish_after,0);
  assert.equal(await dialog.getByRole("checkbox").count(),0);
  preview.run_id="2".repeat(32);
  await btn(p,"Reload preview").click();
  await dialog.getByText(/Couldn’t verify/).waitFor();
  assert.equal(await dialog.locator(".ad-edition").count(),0);
  preview.run_id=source.id;
  preview.version="receipt-2";
  await btn(p,"Reload preview").click();
  assert.ok(await btn(p,"Approve for Outreach").isDisabled());
  await dialog.getByRole("checkbox").check();
  item.work.marketing.id++;
  await refreshHistory(p);
  await dialog.getByText(/This brief has changed/).waitFor();
  assert.equal(await dialog.locator(".ad-edition, input, .ad-actions button").count(),0);
  assert.equal(posts.length,1);
  assert.deepEqual(writes,[]);
});

test("approved private work opens a fresh Outreach set even with another approved set on this run",async t=>{
  const {p,item,writes}=await acceptedBrief(t,320);
  const reads=[], old="c".repeat(32);
  await p.route(origin+"/api/outreach?*",route=>{
    const req=route.request();
    reads.push([req.method(),new URL(req.url()).search]);
    return route.fulfill({json:{
      runs:[{id:source.id,topic:source.title,eligible:true}],model_available:true,model_configured:true,
      channels:[{id:"x",label:"X",max_chars:220}],
      campaigns:[{id:old,run_id:source.id,created_at:now-350,status:"approved",channels:["x"],sources:[],evidence:[],
        pieces:[{channel:"x",revision:1,status:"approved",text:"An unrelated approved campaign",title:"",body:"Prior",slides:[],evidence_ids:[]}]}]
    }});
  });
  const link=p.getByRole("link",{name:"Open source in Outreach"});
  assert.equal(await link.getAttribute("href"),"/outreach/?run="+source.id+"&set=new");
  await link.click();
  await p.locator("#compose").waitFor();
  assert.equal(await p.inputValue("#run"),source.id);
  assert.equal(await p.inputValue("#campaign"),"new");
  assert.equal(await p.locator("#brief-title").innerText(),source.title);
  assert.equal(await p.locator("#workspace").isVisible(),false);
  assert.ok(!(await p.locator("body").innerText()).includes(item.work.marketing.body));
  assert.deepEqual(reads,[["GET","?run="+source.id]]);
  assert.deepEqual(writes,[]);
});

test("Postmill delivery warnings are separate from local drafts, and a source-free handoff stays local",async t=>{
  const {p,item,board,writes}=await acceptedBrief(t,320);
  item.source=null;
  board.signals.media={delivery_attention:1};
  board.signals.outreach.review=0;
  await refreshHistory(p);
  const warning=p.locator(".ad-signal").filter({hasText:"delivery to verify"});
  assert.match(await warning.innerText(),/drafts and published posts in Postmill before retrying/);
  assert.equal(await warning.locator("a,button").count(),0);
  assert.equal(await p.locator(".ad-card a").count(),0);
  assert.match(await p.locator(".ad-summary").innerText(),/Postmill/);
  assert.equal(await p.getByRole("link",{name:"Review drafts"}).count(),0);
  await widthOK(p);
  board.signals.media.delivery_attention=0;
  board.signals.outreach.review=1;
  await refreshHistory(p);
  assert.equal(await warning.count(),0);
  assert.equal(await p.getByRole("link",{name:"Review drafts"}).getAttribute("href"),"/outreach/");
  assert.deepEqual(writes,[]);
});

for (const change of ["foreground","metadata","hold","revision","evidence","navigate","lock"])
test("a pending local handoff follows the accepted revision across "+change,async t=>{
  const {p,item,save,writes}=await acceptedBrief(t);
  const downloads=[];
  p.on("download",file=>downloads.push(file));
  const packet={project_id:item.project_id,revision:item.revision,scope:"Local",review:{},work:item.work};
  let release;
  const held=new Promise(resolve=>{release=resolve;});
  let complete;
  const completed=new Promise(resolve=>{complete=resolve;});
  await p.route(origin+"/api/private/organization/handoff?*",async route=>{
    await held;
    try { await route.fulfill({json:packet}); } finally { complete(); }
  });
  const started=p.waitForRequest(r=>r.url().includes("/handoff?"));
  await save.click();
  await started;
  assert.ok(await save.isDisabled());
  if (change==="lock") {
    await btn(p,"Lock").click();
    await p.locator("#gate").waitFor();
  } else if (change==="navigate") {
    await p.locator('[data-view="decisions"]').click();
    await p.locator('[data-view="studio"]').click();
  } else {
    if (change==="hold") item.issue="source";
    if (change==="revision") item.revision++;
    if (change==="evidence") item.source={...source,id:"e".repeat(32)};
    if (change==="metadata") item.lead_name="Another lead";
    await refreshHistory(p);
  }
  const valid=change==="foreground"||change==="metadata";
  if (valid) assert.ok(await save.isDisabled());
  const done=valid?p.waitForEvent("download"):null;
  release();
  await completed;
  if (valid) {
    assert.equal((await done).suggestedFilename(),"studio-brief-7-review-17.json");
    await p.getByText(/Local JSON copy requested/).waitFor();
    assert.ok(await save.isEnabled());
  } else if (["hold","revision","evidence"].includes(change)) {
    await p.getByText(/Handoff #7 changed/).waitFor();
  }
  await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  assert.equal(downloads.length,valid?1:0);
  assert.deepEqual(writes,[]);
});

for (const width of [320,390,1280]) test("Direction is private and saves without starting at "+width+"px",async t=>{
  const {p,writes,data}=await pageFor(t,{width,height:width===320?520:844,query:"&direction=1",direction:true});
  const modal=p.locator("#settings");
  await modal.waitFor();
  assert.equal(new URL(p.url()).searchParams.has("direction"),false);
  assert.equal(await p.locator("#go").isVisible(),false);
  assert.equal(await p.locator("#charter li").count(),11);
  assert.match(await p.locator("#mail-count").innerText(),/5 of 42/);
  await p.locator("#funding summary").click();
  assert.deepEqual(await p.locator("#uses dt").allTextContents(),["Engineering","Developers","Community","Marketing","Managers"]);
  assert.match(await p.locator("#funding").innerText(),/Studio cannot move money/);
  await p.locator("#funding summary").click();
  await p.locator("#channels summary").click();
  assert.match(await p.locator("#platforms").innerText(),/微信 WeChat/);
  assert.deepEqual(await p.locator("#channel-totals dd").allTextContents(),["1 of 10","0 of 10","0 of 10"]);
  assert.match(await p.locator("#mail-progress").innerText(),/1 asking for help/);
  assert.equal(await modal.evaluate(el=>el.scrollWidth<=el.clientWidth+1),true);
  await p.locator("#goal").fill("Check the local onboarding guide.");
  assert.match(await p.locator("#mail-existing").innerText(),/5 project addresses stay connected/);
  data.markets.coverage.email.linked++;
  data.markets.coverage.email.personal++;
  data.markets.coverage.email.choosing--;
  data.markets.coverage.marketing.attention=1;
  await p.evaluate(()=>document.dispatchEvent(new Event("visibilitychange")));
  await p.locator("#mail-count").filter({hasText:"6 of 42"}).waitFor();
  assert.match(await p.locator("#channel-note").textContent(),/1 linked account needs attention/);
  assert.equal(await p.locator("#goal").inputValue(),"Check the local onboarding guide.");
  await p.locator("#staffing").press("Enter");
  await p.locator("#plan details").last().locator("summary").click();
  await p.locator("#budget").fill("12");
  await p.locator("#budget").press("Enter");
  assert.deepEqual(writes,[]);
  await p.locator("#save").click();
  await modal.waitFor({state:"hidden"});
  assert.deepEqual(writes.map(x=>[x.action,x.goal,x.budget]),[["configure","Check the local onboarding guide.",12]]);
  await p.locator("#lock-owner").click();
  await p.locator("#inside").waitFor({state:"hidden"});
  for (const id of ["purpose","charter","earning","uses","review-funding","mail-count","mail-existing","mail-policy","channel-totals","platforms","fieldwork"])
    assert.equal(await p.locator("#"+id).textContent(),"");
  assert.equal(await p.locator("#goal").inputValue(),"");
});

test("the charter link opens ten rules and a separate bonus without starting",async t=>{
  const {p,writes}=await pageFor(t,{width:390,query:"&direction=charter",direction:true});
  await p.locator("#principles[open]").waitFor();
  assert.equal(await p.locator("#point-count").innerText(),"10 rules + bonus");
  assert.equal(await p.locator("#charter li:not(.bonus)").count(),10);
  assert.match(await p.locator("#charter li.bonus").innerText(),/^Bonus/);
  assert.equal(await p.locator("#principles summary").evaluate(el=>el===document.activeElement),true);
  assert.equal(await p.locator("#go").isVisible(),false);
  assert.equal(await p.locator("#settings").evaluate(el=>el.scrollWidth<=el.clientWidth+1),true);
  await p.locator("#close").click();
  assert.deepEqual(writes,[]);
});

for (const width of [320,390,1280]) test("regional API access opens privately and polls without posting at "+width+"px",async t=>{
  const {p,writes,data}=await pageFor(t,{width,height:width===320?520:844,query:"&direction=regions",direction:true});
  const dialog=p.locator("#settings");
  await p.locator("#markets[open]").waitFor();
  assert.equal(new URL(p.url()).searchParams.has("direction"),false);
  assert.equal(await p.locator("#go").isVisible(),false);
  assert.equal(await p.locator("#markets summary").evaluate(el=>el===document.activeElement),true);
  const title=await p.locator("#markets summary").boundingBox();
  const header=await p.locator("#settings .section-heading").boundingBox();
  assert.ok(title.y>=header.y+header.height-1);
  assert.match(await p.locator("#service-scope").innerText(),/Studio host/);
  assert.deepEqual(await p.locator("#fieldwork p").allTextContents(),data.markets.fieldwork);
  assert.deepEqual(await p.locator("#service-totals dd").allTextContents(),["5","2","1"]);
  assert.match(await p.locator("#service-state").innerText(),/1 link needs attention.+checks are off/);
  assert.equal(await dialog.evaluate(el=>el.scrollWidth<=el.clientWidth+1),true);
  data.markets.coverage.services={email:5,x:1,reddit:0,attention:0};
  await p.evaluate(()=>document.dispatchEvent(new Event("visibilitychange")));
  await p.locator("#service-state").filter({hasNotText:"attention"}).waitFor();
  assert.deepEqual(await p.locator("#service-totals dd").allTextContents(),["5","1","0"]);
  await p.locator("#close").click();
  assert.deepEqual(writes,[]);
  await p.locator("#lock-owner").click();
  await p.locator("#inside").waitFor({state:"hidden"});
  for(const id of ["service-totals","service-state","service-scope","fieldwork"])
    assert.equal(await p.locator("#"+id).textContent(),"");
});

test("Start requires an explicit confirmation and respects the original budget",async t=>{
  const {p,writes}=await pageFor(t,{direction:true});
  await p.locator("#direction").click();
  assert.equal(await p.locator("#go").isVisible(),false);
  await p.locator("#close").click();
  await p.locator("#run").click();
  await p.locator("#testnet").press("Enter");
  await p.locator("#plan details").last().locator("summary").click();
  await p.locator("#budget").press("Enter");
  assert.deepEqual(writes,[]);
  await p.locator("#go").click();
  await p.locator("#settings").waitFor({state:"hidden"});
  assert.deepEqual(writes.map(x=>[x.action,x.budget,x.testnet]),[["start",6,false]]);
});
