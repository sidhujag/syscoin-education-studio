// Run node --test tests/attention_ui.cjs with playwright-core and an optional CHROME_PATH.
// All requests use synthetic fixture data or static files from this checkout.
const {test,before,after}=require("node:test");
const assert=require("node:assert/strict");
const path=require("node:path");
const {chromium}=require("playwright-core");
const origin="http://localhost:39777",base="/api/private",run="a".repeat(32);
let browser;
before(async()=>{browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_PATH});});
after(async()=>{await browser?.close();});

function records(){
  const subjects=["Review a change in network activity","Check the new version before release","Review the proof of work preview",
    "Which account should introduce this lesson?","Verify the release timeline","Review updated data availability wording",
    "Confirm the lesson’s primary source","Approve the caption for this week’s preview","Choose the order of the examples","Review a community correction"];
  const rows=Array.from({length:161},(_,i)=>({
    id:i+1,group:i===0?"network":i<3?"review":i<10?"decision":"discussion",
    title:subjects[i]||"How do I find the public documentation? · "+(i+1),
    body:i===159?"The hidden needle is in an older discussion.":"The latest activity report differs from the previous reading. Is the change expected?",
    speaker:i<10?"Studio":"Reader "+(i+1),speaker_role:i<10?"researcher":"reader",origin:i<10?"system":"community",
    category:i===1?"security":i===4?"release_authority":"owner_question",reason:"Review the source before the studio replies.",
    status:i===160?"resolved":"open",unread:i<160,updated_at:Math.floor(Date.now()/1000)-i*7200,actions:[]
  }));
  rows[1].triage_id=7;
  rows[2].preview_review={presentation_format:"one-proof",preview_path:"/runs/"+run+"/episode/",video_path:"/runs/"+run+"/video.mp4",profile:"@example",caption:"The reviewed caption."};
  return rows;
}
function slice(rows,params){
  const views={open:rows.filter(i=>i.status!=="resolved"),unread:rows.filter(i=>i.unread),resolved:rows.filter(i=>i.status==="resolved"),all:rows};
  views.priority=views.open.filter(i=>i.group!=="discussion");
  views.discussion=views.open.filter(i=>i.group==="discussion");
  const counts=Object.fromEntries(Object.entries(views).map(([name,items])=>[name,items.length]));
  let view=params.get("view"),q=params.get("q")||"",offset=Number(params.get("offset"));
  const selected=Number(params.get("selected")),limit=36;
  let matches=views[view].filter(i=>[i.title,i.body,i.speaker].join(" ").toLowerCase().includes(q.toLowerCase()));
  if(selected&&rows.some(i=>i.id===selected)){
    if(!matches.some(i=>i.id===selected)){view="all";q="";matches=rows;}
    offset=matches.findIndex(i=>i.id===selected);
  }
  const total=matches.length;
  offset=Math.floor(Math.min(offset,Math.max(total-1,0))/limit)*limit;
  return {items:matches.slice(offset,offset+limit),page:{view,q,total,offset,limit,counts},summary:{open:counts.open,unread:counts.unread},
    daybreak:true,sources:{feeds:[{label:"Forum",status:"Watching"}],x_enabled:false}};
}
async function fixture(t,{width=1280,height=820,authenticated=true}={}){
  const page=await browser.newPage({viewport:{width,height},isMobile:width<=600,hasTouch:width<=600});
  page.setDefaultTimeout(4500);
  const errors=[];
  page.on("pageerror",error=>errors.push(error.message));
  t.after(async()=>{await page.close();assert.deepEqual(errors,[]);});
  const app={page,authenticated,rows:records(),reads:[],posts:[],voice:{guide:"Check the original source.",examples:[],public_reasoning_examples:[]},
    async start(query=""){
      await page.goto(origin+"/attention/"+query);
      if(app.authenticated)await page.waitForSelector('#items[aria-busy="false"]');
    },
    async shot(name){
      if(process.env.ATTENTION_UI_SHOTS)await page.screenshot({path:path.join(process.env.ATTENTION_UI_SHOTS,name+".png")});
    }};
  const files={"/attention/":"attention.html","/attention.js":"attention.js","/attention.css":"attention.css","/syscoin-mark.svg":"syscoin-mark.svg"};
  await page.context().route("**/*",async route=>{
    const request=route.request(),url=new URL(request.url()),pathname=url.pathname;
    if(url.origin!==origin){errors.push("Unexpected origin "+url.origin);return route.abort();}
    if(files[pathname])return route.fulfill({path:path.join(__dirname,"../web",files[pathname])});
    const api=pathname.slice(base.length);
    if(api==="/owner/unlock"||api==="/owner/logout")app.authenticated=api==="/owner/unlock";
    if(api.startsWith("/owner/"))return route.fulfill({json:{authenticated:app.authenticated,unlock_code:"ABCD1234",can_unlock:true}});
    if(request.method()==="GET")app.reads.push(url);
    else app.posts.push({api,data:request.postDataJSON()});
    if(!app.authenticated)return route.fulfill({status:403,json:{error:"Owner session ended."}});
    const custom=await app.override?.(api,url.searchParams,request);
    if(custom)return route.fulfill(custom);
    if(api==="/attention"){
      if(!url.searchParams.has("view")){errors.push("Legacy endpoint truncated results");return route.abort();}
      return route.fulfill({json:slice(app.rows,url.searchParams)});
    }
    if(api==="/voice"){
      if(request.method()==="POST")app.voice.guide=request.postDataJSON().guide;
      return route.fulfill({json:app.voice});
    }
    if(api==="/items/7")return route.fulfill({json:{title:"Private observation",status:"queued",evidence:"Source available."}});
    if(api==="/followup")return route.fulfill({json:{id:9}});
    if(api==="/review")return route.fulfill({json:{status:"checking_source_references"}});
    if(api==="/attention/add"){
      const row={...app.rows[3],id:162,...request.postDataJSON()};
      app.rows.unshift(row);return route.fulfill({json:{id:row.id}});
    }
    if(api==="/attention/action"){
      const data=request.postDataJSON(),row=app.rows.find(i=>i.id===data.id);
      row.unread=data.action==="reopen";row.actions.push(data);
      row.status={resolve:"resolved",acknowledge:"acknowledged",reopen:"open",security:"open"}[data.action];
      if(data.action==="security"){row.triage_id=7;row.category="security";row.group="review";}
      if(data.save_voice)app.voice.examples.push({body:data.note});
      return route.fulfill({json:row});
    }
    if(api.startsWith("/attention/")){
      const row=app.rows.find(i=>i.id===Number(api.split("/").pop()));
      return route.fulfill(row?{json:row}:{status:404,json:{error:"Missing item."}});
    }
    errors.push("Unexpected request "+pathname);return route.abort();
  });
  return app;
}
const waitForText=(page,selector,text)=>page.locator(selector).filter({hasText:text}).first().waitFor();
const fits=async page=>assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));

for(const [width,height] of [[1280,820],[390,844],[320,568],[320,360]])test("priority and discussions at "+width+" × "+height,async t=>{
  const app=await fixture(t,{width,height}),{page}=app;
  await app.start();
  if(width>760)await page.waitForSelector("#current h2");
  assert.equal(await page.textContent("#count"),"1–36 of 160");
  assert.equal(await page.textContent('[data-view=priority] span'),"10");
  assert.equal(await page.textContent('[data-view=discussion] span'),"150");
  await fits(page);
  await app.shot("inbox-"+width+"-"+height);
  await page.click("[data-view=priority]");
  await waitForText(page,"#count","1–10 of 10");
  assert.equal(await page.locator("#items button").count(),10);
  await page.click('[data-item="1"]');
  await waitForText(page,"#current h2",app.rows[0].title);
  await waitForText(page,"#current .byline","Network report");
  assert.ok(await page.locator("[data-item='1']").evaluate(b=>b.classList.contains("unread")));
  await fits(page);
  await app.shot("detail-"+width+"-"+height);
  if(width<=760){
    await page.click("#back");
    await page.waitForSelector("#items");
  }
  await page.click("[data-view=discussion]");
  await waitForText(page,"#count","1–36 of 150");
  await page.click("#next");
  await waitForText(page,"#count","37–72 of 150");
  await page.click('[data-item="76"]');
  await waitForText(page,"#current h2",app.rows[75].title);
  if(width<=760){
    await page.goBack();
    await page.waitForSelector("#items");
    assert.equal(await page.evaluate(()=>document.activeElement.dataset.item),"76");
    assert.ok(await page.locator("#items").evaluate(items=>items.scrollTop>0));
  }
  await page.click("#previous");
  await waitForText(page,"#count","1–36 of 150");
  assert.deepEqual(app.posts,[]);
});

test("pairing, manual lock and expiry clear private data and drafts",async t=>{
  const app=await fixture(t,{authenticated:false}),{page}=app;
  await app.start("?item=160");
  await page.waitForSelector("#unlock:enabled");
  assert.deepEqual(app.reads,[]);
  assert.equal(await page.locator("#desk").isVisible(),false);
  await page.click("#owner-pairing summary");
  assert.match(await page.textContent("#owner-pair-command"),/ABCD1234 --owner --port 39777$/);
  await page.click("#unlock");
  await waitForText(page,"#current h2",app.rows[159].title);
  await page.fill(".reply textarea","Sensitive follow-up.");
  await page.click("#add");await page.fill('#intake [name="body"]',"Sensitive intake.");await page.keyboard.press("Escape");
  await page.click("#more summary");await page.click("#lock-owner");
  await page.waitForSelector("#gate");
  assert.equal(await page.inputValue('#intake [name="body"]'),"");
  assert.equal(await page.inputValue("#guide"),"");
  assert.doesNotMatch(await page.textContent("body"),/hidden needle|Sensitive|Review the proof|Watching|Reader 160/);
  await page.click("#unlock");
  await page.waitForSelector(".reply textarea");
  assert.equal(await page.inputValue(".reply textarea"),"");
  await page.fill("#query","needle");await page.press("#query","Enter");
  await waitForText(page,"#count","1–1 of 1");
  app.authenticated=false;
  await page.click("#refresh");
  await page.waitForSelector("#gate");
  assert.equal(await page.inputValue("#query"),"");
  assert.equal(await page.textContent("#items"),"");
  assert.equal(await page.locator("#owner-nav").isVisible(),false);
  assert.deepEqual(app.posts,[]);
});

test("all 160 open items are reachable, and deep links locate older, resolved and unavailable items",async t=>{
  const app=await fixture(t),{page}=app;
  await app.start();
  const found=[];
  for(let i=0;i<5;i++){
    if(i)await page.click("#next");
    await waitForText(page,"#count",String(i*36+1)+"–");
    found.push(...await page.locator("#items .item").evaluateAll(items=>items.map(item=>Number(item.dataset.item))));
  }
  assert.deepEqual(found,app.rows.slice(0,160).map(row=>row.id));
  assert.equal(await page.isDisabled("#next"),true);
  await app.start("?item=160");
  await waitForText(page,"#current blockquote","hidden needle");
  await waitForText(page,"#count","145–160 of 160");
  assert.ok(app.reads.some(url=>url.searchParams.get("selected")==="160"));
  assert.ok(await page.locator('[data-item="160"]').evaluate(row=>row.getBoundingClientRect().bottom<=row.parentElement.getBoundingClientRect().bottom+1));
  await app.start("?item=161");
  await waitForText(page,"#current h2",app.rows[160].title);
  assert.equal(await page.getAttribute('[data-view="all"]',"aria-pressed"),"true");
  await waitForText(page,"#current button","Reopen");
  await app.start("?item=999");
  await waitForText(page,"#current","unavailable");
  await app.start("?item=9e9");
  assert.equal(await page.getAttribute('[data-item="1"]',"aria-pressed"),"true");
  assert.deepEqual(app.posts,[]);
});

test("search stays private and the latest view wins against a slow search or item",async t=>{
  const app=await fixture(t),{page}=app;
  await app.start();
  let releaseSearch,releaseItem;
  app.override=(api,params)=>{
    if(api==="/attention"&&params.get("q")==="older")return new Promise(resolve=>{releaseSearch=resolve;});
    if(api==="/attention/3")return new Promise(resolve=>{releaseItem=resolve;});
  };
  await page.fill("#query","older");
  await page.waitForRequest(request=>new URL(request.url()).searchParams.get("q")==="older");
  await page.fill("#query","hidden needle");await page.press("#query","Enter");
  await waitForText(page,"#count","1–1 of 1");
  await waitForText(page,"#current blockquote","hidden needle");
  const slowSearch=page.waitForResponse(response=>new URL(response.url()).searchParams.get("q")==="older");
  releaseSearch();await slowSearch;
  assert.equal(await page.inputValue("#query"),"hidden needle");
  assert.equal(page.url(),origin+"/attention/");
  assert.equal(await page.textContent("[data-view=open] span"),"160");
  await page.click("[data-view=priority]");
  await waitForText(page,"#items","No matches");
  await page.click("#clear-query");await waitForText(page,"#count","1–10 of 10");
  await page.click('[data-item="3"]');
  await page.click('[data-item="4"]');
  await waitForText(page,"#current h2",app.rows[3].title);
  const slowItem=page.waitForResponse(response=>response.url().endsWith("/attention/3"));
  releaseItem();await slowItem;
  await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  assert.equal(await page.textContent("#current h2"),app.rows[3].title);
  assert.deepEqual(app.posts,[]);
});

test("drafts are isolated per item, consent never follows navigation, and changes require explicit actions",async t=>{
  const app=await fixture(t),{page}=app;
  await app.start();
  await page.fill(".reply textarea","Keep this note.");
  await page.check(".reply input");
  await page.click('[data-item="4"]');await waitForText(page,"#current h2",app.rows[3].title);
  assert.equal(await page.inputValue(".reply textarea"),"");
  assert.equal(await page.isChecked(".reply input"),false);
  await page.click('[data-item="1"]');await waitForText(page,"#current h2",app.rows[0].title);
  assert.equal(await page.inputValue(".reply textarea"),"Keep this note.");
  assert.equal(await page.isChecked(".reply input"),false);
  await page.check(".reply input");await page.getByRole("button",{name:"Acknowledge"}).click();
  await waitForText(page,"#status","acknowledged");
  assert.deepEqual(app.posts.map(p=>p.data),[{id:1,action:"acknowledge",note:"Keep this note.",save_voice:false}]);
  await waitForText(page,"#current .byline","Acknowledged");
  await page.check(".reply input");await page.getByRole("button",{name:"Resolve privately"}).click();
  await waitForText(page,"#status","Enter your reply");
  assert.equal(app.posts.length,1);
  await page.fill(".reply textarea","I approve this example.");await page.getByRole("button",{name:"Resolve privately"}).click();
  await waitForText(page,"#status","Approved voice example saved");
  assert.deepEqual(app.posts[1].data,{id:1,action:"resolve",note:"I approve this example.",save_voice:true});
  assert.equal(await page.textContent("[data-view=open] span"),"159");
  await page.click("#more summary");await page.click('[data-open=preferences]');
  await waitForText(page,"#examples","I approve this example.");
  await page.keyboard.press("Escape");
  await page.click("[data-view=resolved]");await page.getByRole("button",{name:"Reopen"}).click();
  await waitForText(page,"#status","reopened");
  assert.equal(await page.textContent("[data-view=open] span"),"160");
  assert.deepEqual(app.posts[2].data,{id:1,action:"reopen",note:"",save_voice:false});
});

test("paging uses the matching snapshot and restarts from page one when entries change",async t=>{
  const app=await fixture(t),{page}=app;
  const requests=[];
  let snapshot="a".repeat(64);
  app.override=(api,params)=>{
    if(api!=="/attention")return;
    requests.push(Object.fromEntries(params));
    if(params.has("snapshot")&&params.get("snapshot")!==snapshot)return {status:409,json:{error:"Inbox changed."}};
    const json=slice(app.rows,params);json.page.snapshot=snapshot;
    return {json};
  };
  await app.start();
  assert.equal(requests.at(-1).snapshot,undefined);
  await page.click("#next");await waitForText(page,"#count","37–72 of 160");
  assert.equal(requests.at(-1).snapshot,snapshot);
  await page.click("#previous");await waitForText(page,"#count","1–36 of 160");
  assert.equal(requests.at(-1).snapshot,snapshot);
  await page.click("#refresh");await page.waitForSelector("#refresh:enabled");
  assert.equal(requests.at(-1).snapshot,undefined);
  await page.click("[data-view=discussion]");await waitForText(page,"#count","1–36 of 150");
  assert.equal(requests.at(-1).snapshot,undefined);
  await page.fill("#query","Reader");await page.press("#query","Enter");
  await page.waitForSelector("#refresh:enabled");
  assert.equal(requests.at(-1).snapshot,undefined);
  assert.equal(requests.at(-1).q,"Reader");
  const old=snapshot;snapshot="b".repeat(64);app.rows[17].status="resolved";
  await page.click("#next");await waitForText(page,"#count","1–36 of 149");
  await waitForText(page,"#status","Inbox changed. Showing the first page again.");
  assert.deepEqual(requests.slice(-2),[{view:"discussion",offset:"36",q:"Reader",snapshot:old},{view:"discussion",offset:"0",q:"Reader"}]);
  await page.click("#next");await waitForText(page,"#count","37–72 of 149");
  assert.equal(requests.at(-1).snapshot,snapshot);
  assert.deepEqual(app.posts,[]);
});

test("a confirmed mutation retires its form before a failed read, and retry clears the error",async t=>{
  const app=await fixture(t),{page}=app;
  await app.start("?item=4");
  await page.fill(".reply textarea","Save once.");
  let failList=true;
  app.override=api=>{
    if(api==="/attention"&&failList){
      failList=false;return {status:503,json:{error:"Offline."}};
    }
  };
  await page.getByRole("button",{name:"Resolve privately"}).click();
  await waitForText(page,"#status","Resolved privately. Refresh");
  assert.equal(await page.locator(".reply textarea").count(),0);
  assert.equal(await page.locator("#current button:enabled").count(),0);
  assert.equal(app.posts.length,1);
  await page.click("#refresh");await waitForText(page,"#current .byline","Resolved");
  assert.equal(await page.inputValue(".reply textarea"),"");
  await page.click("[data-view=open]");await waitForText(page,"#count","1–36 of 159");
  failList=true;
  await page.click("#next");await page.waitForSelector("#notice.error");
  await page.getByRole("button",{name:"Try again"}).click();
  await waitForText(page,"#count","37–72 of 159");
  assert.ok(await page.isHidden("#notice.error"));
});

test("old mutation cannot overwrite a later navigation or restore its expired results",async t=>{
  const app=await fixture(t),{page}=app;
  await app.start();
  let finishAction,finishRead;
  const pendingAction=new Promise(resolve=>{finishAction=resolve;}),pendingRead=new Promise(resolve=>{finishRead=resolve;});
  let first=true;
  app.override=async(api,params)=>{
    if(api==="/attention/action")await pendingAction;
    if(api==="/attention"&&params.get("offset")==="36"&&first){
      first=false;
      const stale=slice(app.rows,params);stale.items=[];
      await pendingRead;return {json:stale};
    }
  };
  const sent=page.waitForRequest(r=>r.url().endsWith("/attention/action"));
  await page.getByRole("button",{name:"Acknowledge",exact:true}).click();await sent;
  const read=page.waitForRequest(r=>new URL(r.url()).searchParams.get("offset")==="36");
  await page.click("#next");await read;
  finishAction();await waitForText(page,"#status","Item acknowledged.");
  finishRead();await waitForText(page,"#count","37–72 of 160");
  assert.equal(await page.textContent('[data-view="unread"] span'),"159");
  assert.equal(await page.locator("#items .item").first().getAttribute("data-item"),"37");
});

test("opening reviews is read-only, preview links are local and security items cannot become voice examples",async t=>{
  const app=await fixture(t),{page}=app;
  app.rows[2].refs=["javascript:bad()","https://example.invalid/source"];
  app.rows[2].title="<b>Caption ready</b>";
  app.rows[2].body="Line one\n<img src=x>\nLine three";
  app.rows[2].preview_review.video_path="//example.invalid/video.mp4";
  await app.start("?item=3");await page.waitForSelector("#current blockquote");
  assert.equal(await page.locator("#current img,#current b").count(),0);
  assert.deepEqual(await page.locator("#current a").evaluateAll(links=>links.map(a=>a.getAttribute("href"))),
    ["/runs/"+run+"/episode/","https://example.invalid/source"]);
  await page.click('[data-item="2"]');
  await page.waitForSelector("#current .reply");
  assert.equal(await page.locator("#current .reply input").count(),0);
  await waitForText(page,"#current","Private observation");
  assert.deepEqual(app.posts,[]);
  await page.getByLabel("Question for the security reviewer").fill("Which source was reviewed?");
  await page.getByRole("button",{name:"Queue private follow-up"}).click();
  await waitForText(page,"#status","queued as report 9");
  assert.deepEqual(app.posts,[{api:"/followup",data:{id:7,question:"Which source was reviewed?"}}]);
  await page.getByRole("button",{name:"Run private security review"}).click();
  await waitForText(page,"#status","Checking source references");
  assert.deepEqual(app.posts[1],{api:"/review",data:{id:7}});
  await page.click('[data-item="4"]');
  await page.getByRole("button",{name:"Refer to security review"}).click();
  await waitForText(page,"#status","Referred for private security review");
  assert.deepEqual(app.posts[2].data,{action:"security",id:4,save_voice:false,note:""});
  assert.equal(await page.locator("#current .reply input").count(),0);
});

test("new discussion, guide, and monitored sources remain available on a phone",async t=>{
  const app=await fixture(t,{width:320,height:568}),{page}=app;
  await app.start();
  await page.click("#more summary");await page.click("[data-open=monitored]");
  await waitForText(page,"#sources","Forum · Watching");
  await page.click("#monitored [data-close]");
  await page.click("#more summary");await page.click("[data-open=preferences]");
  await page.fill("#guide","Tell me if there is a disagreement.");
  await page.click("#voice button");await waitForText(page,"#voice output","guide saved");
  assert.equal(app.voice.guide,"Tell me if there is a disagreement.");
  await page.click("#preferences [data-close]");
  await page.click("[data-view=resolved]");await waitForText(page,"#count","1–1 of 1");
  await page.click("#add");
  await page.fill('#intake [name="title"]',"A new question");
  await page.fill('#intake [name="body"]',"A discussion for the private inbox.");
  await fits(page);
  await page.click("#intake button");await waitForText(page,"#current h2","A new question");
  assert.equal(await page.getAttribute('[data-view="all"]',"aria-pressed"),"true");
  assert.equal(page.url(),origin+"/attention/?item=162");
  assert.deepEqual(app.posts.map(p=>p.api),["/voice","/attention/add"]);
  await page.click("#back");await page.waitForSelector("#items");
  await page.click("#add");
  assert.equal(await page.inputValue('#intake [name="body"]'),"");
});

test("keyboard navigation moves focus without changing read state",async t=>{
  const app=await fixture(t),{page}=app;
  await app.start();
  await page.focus('[data-item="1"]');
  await page.keyboard.press("ArrowDown");
  assert.equal(await page.evaluate(()=>document.activeElement.dataset.item),"2");
  await page.keyboard.press("End");
  assert.equal(await page.evaluate(()=>document.activeElement.dataset.item),"36");
  await page.keyboard.press("Enter");
  await waitForText(page,"#current h2",app.rows[35].title);
  assert.equal(await page.evaluate(()=>document.activeElement.tagName),"H2");
  await page.keyboard.press("Escape");
  assert.equal(await page.evaluate(()=>document.activeElement.dataset.item),"36");
  await page.press("#next","Enter");
  await waitForText(page,"#count","37–72 of 160");
  await page.waitForFunction(()=>document.activeElement.id==="items");
  await page.keyboard.press("Tab");
  assert.equal(await page.evaluate(()=>document.activeElement.dataset.item),"37");
  assert.deepEqual(app.posts,[]);
});

test("a delayed mobile refresh cannot reopen an item after Back",async t=>{
  const app=await fixture(t,{width:320,height:568}),{page}=app;
  await app.start();
  await page.click('[data-item="9"]');await waitForText(page,"#current h2",app.rows[8].title);
  let release;
  const pending=new Promise(resolve=>{release=resolve;});
  app.override=async api=>{if(api==="/attention")await pending;};
  const request=page.waitForRequest(r=>new URL(r.url()).searchParams.get("selected")==="9");
  await page.click("#refresh");await request;
  await page.click("#back");await page.waitForSelector("#items");
  release();await page.waitForSelector("#refresh:enabled");
  assert.equal(await page.isVisible("#items"),true);
  assert.equal(await page.isVisible("#current"),false);
  assert.equal(page.url(),origin+"/attention/");
  assert.deepEqual(app.posts,[]);
});

test("a historical pause notice precedes the original reading without changing status",async t=>{
  const app=await fixture(t,{width:390,height:844}),{page}=app;
  const item=app.rows[0];
  item.status="acknowledged";item.unread=false;
  item.network_notice="These historical bridge readings used older pause controls. Check current v32 readings.";
  await app.start();
  await waitForText(page,"[data-item='1']","Historical bridge readings");
  await page.click("[data-item='1']");
  await waitForText(page,"#current .byline","Acknowledged");
  await waitForText(page,"#current .network-notice","v32");
  await waitForText(page,"#current blockquote",item.body);
  assert.ok(await page.locator("#current").evaluate(el=>
    el.querySelector(".network-notice").offsetTop < el.querySelector("blockquote").offsetTop));
  await fits(page);
  assert.deepEqual(app.posts,[]);
});

// Serve the real SQLite projections to intercepted requests. No server or
// external feed is used, and each viewport gets a new synthetic archive.
for(const [width,height] of [[1280,820],[390,844],[320,360]])test("review activity at "+width+" × "+height,async t=>{
  const fs=require("node:fs"),os=require("node:os"),{execFileSync}=require("node:child_process");
  const dir=fs.mkdtempSync(path.join(os.tmpdir(),"studio-activity-"));
  t.after(()=>fs.rmSync(dir,{recursive:true,force:true}));
  const app=await fixture(t,{width,height}),{page}=app;
  app.override=(api,params,request)=>{
    if(!api.startsWith("/attention"))return;
    const query=Object.fromEntries(params);
    assert.ok([...params].length<=5);
    const input=JSON.stringify([dir,api,query,request.postDataJSON()]);
    const result=execFileSync("python3",["-B","-c",[
      "import sys,json",
      "from pathlib import Path",
      "from tests.test_inbox_activity import seed_archive",
      "from studio import attention,triage,review_archive",
      "directory,api,query,data=json.load(sys.stdin)",
      "path=Path(directory)/'studio.sqlite'",
      "if not triage._file(path).exists():",
      "    seed_archive(path)",
      ...(width===390?[
        "    private=triage._file(path).resolve()",
        "    plan=review_archive.run(private)",
        "    assert review_archive.run(private,apply=plan['apply_digest'])['archived']==153"
      ]:[]),
      "    for i in range(11):",
      "        attention.enqueue(path,event_key=str(i),title='Decision',body='Check the original',require_owner=True)",
      "if api=='/attention': result=attention.inbox_page(path,{k:[v] for k,v in query.items()})",
      "elif api=='/attention/action': result=attention.act(path,data['id'],data['action'])",
      "else: result=attention.get_item(path,int(api.split('/')[-1]))",
      "print(json.dumps(result))",
    ].join('\n')],{input,cwd:path.join(__dirname,"..")});
    return {json:JSON.parse(result)};
  };
  await app.start();
  await waitForText(page,"[data-view=open] span","11");
  await waitForText(page,"[data-view=activity] span","153");
  await fits(page);
  await page.click("[data-view=activity]");
  await waitForText(page,"#count","4 groups");
  await waitForText(page,"[data-history='78']","78 requests");
  await page.click("[data-history='78']");
  await waitForText(page,"#count","1–36 of 78");
  await fits(page);
  assert.ok(await page.locator("#items").evaluate(el=>el.clientHeight>=44));
  await page.click("#next");
  await waitForText(page,"#count","37–72 of 78");
  await page.click("[data-item='42']");
  await waitForText(page,"#current h2","syscoin/syscoin#10");
  await page.click("#refresh");
  await page.waitForSelector("#refresh:enabled");
  await page.click(".original-decision summary");
  await waitForText(page,".original-decision summary",width===390?"Archived locally":"Original classification");
  await waitForText(page,".original-decision","42 input and 5 output tokens");
  assert.match(await page.locator("#current a").first().getAttribute("href"),/pull\/10#issuecomment-42$/);
  await fits(page);
  assert.deepEqual(app.posts,[]);
  await page.getByRole("button",{name:"Move this request to Open"}).click();
  await waitForText(page,"#status","now in Open");
  await waitForText(page,"[data-view=open] span","12");
  assert.equal(await page.textContent("[data-view=activity] span"),"152");
  assert.deepEqual(app.posts,[{api:"/attention/action",data:{id:42,action:"open_activity"}}]);
  await page.click("#activity-back");
  await waitForText(page,"[data-history='78']","77 requests");
  await page.click("[data-view=open]");
  await page.click("[data-item='42']");
  await waitForText(page,"#current .byline","Unread");
  assert.equal(await page.locator(".original-decision").count(),0);
});
