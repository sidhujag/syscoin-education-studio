// node --test tests/manager_ui.cjs with playwright-core on NODE_PATH.
// Optionally set CHROME_PATH to a local Chromium executable. Every request is intercepted.
const {test,before,after} = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const {chromium} = require("playwright-core");
const origin="http://localhost:39777", base="/api/private/manager";
const run="a".repeat(32), other="b".repeat(32), queueKey="studio.manager.message-queue";
const desk={id:"core-watch",name:"Core Watch",enabled:true,mode:"openai"};
let browser;
before(async()=>{browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_PATH});});
after(async()=>{await browser?.close();});

function turn(request_id,text,reply,commission_id=null,status="done",time=Date.now()){
  const common={request_id,commission_id,created_at:new Date(time).toISOString()};
  return {
    owner:{...common,role:"owner",text,status:"done"},
    reply:{...common,role:"manager",text:reply,status},
    commissions:[]
  };
}
function investigation(id){
  return {request_id:id,id:"commission-1",topic:"How does Syscoin check data availability?",status:"running",
    presentation_format:"investigation",run_id:run,mode:"openai",desk_name:desk.name,desk_id:desk.id,
    progress:{done:2,total:4,stage:"Checking sources"},detail:"Checking sources. 2 of 4 research assignments are complete. Analysis and review come next."};
}
function addInvestigation(data,id="investigation-01"){
  const job=investigation(id), result=turn(id,job.topic,"I queued the investigation with Core Watch.",job.id);
  data.conversation.push(result.owner,result.reply);
  data.commissions.push(job);
  data.standup.active.push({id:run,topic:job.topic,status:"running"});
  return job;
}
async function fixture(t,{width=1280,height=820,authenticated=true}={}){
  const page=await browser.newPage({viewport:{width,height},isMobile:width<600,hasTouch:width<600});
  page.setDefaultTimeout(6000);
  const errors=[];
  page.on("pageerror",err=>errors.push(err.message));
  t.after(async()=>{await page.close();assert.deepEqual(errors,[]);});
  const data={conversation:[],commissions:[],desks:[desk],standup:{counts:{open_attention:2},active:[]},preview_reviews:[]};
  const app={page,data,authenticated,posts:[],lookups:[],operations:[],status:200,reads:0,
    send:async payload=>({json:turn(payload.request_id,payload.text,"Received.")}),
    lookup:async()=>({status:404,json:{error:"Unknown request."}}),
    async start(){
      await page.goto(origin+"/manager/");
      if(app.authenticated)await page.waitForFunction(()=>document.querySelector("#workspace").hidden===false&&
        !document.querySelector("#chat-status").textContent.includes("Loading"));
    },
    async refresh(){
      const next=page.waitForResponse(res=>res.url()===origin+base);
      await page.evaluate(()=>document.dispatchEvent(new Event("visibilitychange")));
      await next;
      await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
    },
    async snapshot(name){
      if(process.env.MANAGER_UI_SHOTS)await page.screenshot({path:path.join(process.env.MANAGER_UI_SHOTS,name+".png")});
    }};
  const files={"/manager/":"manager.html","/manager.js":"manager.js","/manager.css":"manager.css","/syscoin-mark.svg":"syscoin-mark.svg"};
  await page.context().route("**/*",async route=>{
    const req=route.request(),url=new URL(req.url()),pathname=url.pathname;
    if(url.origin!==origin){errors.push("Unexpected origin: "+url.origin);return route.abort();}
    if(files[pathname])return route.fulfill({path:path.join(__dirname,"../web",files[pathname])});
    if(pathname===base+"/session")return route.fulfill({json:{authenticated:app.authenticated,unlock_code:"ABCD1234",can_unlock:true}});
    if(pathname===base+"/unlock"||pathname===base+"/logout"){
      app.authenticated=pathname===base+"/unlock";
      return route.fulfill({json:{authenticated:app.authenticated}});
    }
    if(pathname===base){
      app.reads++;
      return route.fulfill({status:app.status,json:app.status===200?data:{error:"Session ended"}});
    }
    if(pathname===base+"/message"){
      const body=req.postDataJSON();
      app.posts.push(body);
      const response=await app.send(body);
      return response?route.fulfill(response):route.abort();
    }
    if(pathname.startsWith(base+"/requests/message/")){
      const id=pathname.split("/").pop();
      app.lookups.push(id);
      return route.fulfill(await app.lookup(id));
    }
    if([base+"/commission",base+"/admin"].includes(pathname)){
      const body=req.postDataJSON();
      app.operations.push(body);
      const result={...body,summary:"Saved locally.",status:"done",desk_name:desk.name};
      if(pathname===base+"/admin")data.admin.history=[result];
      else data.commissions=[{...result,id:"commission-2",status:"queued"}];
      return route.fulfill({json:result});
    }
    errors.push("Unexpected request: "+pathname);
    return route.abort();
  });
  return app;
}

test("pairing, lock and session expiry remove private UI and pending state",async t=>{
  const app=await fixture(t,{authenticated:false}), {page,data}=app;
  addInvestigation(data);
  await app.start();
  assert.equal(await page.locator("#workspace").isVisible(),false);
  assert.equal(await page.locator("#owner-nav").isVisible(),false);
  await page.click("#unlock");
  await page.waitForSelector("#thread .investigation");
  await page.fill("#prompt","Private draft");
  await page.click("#more summary");
  await page.click("#lock");
  await page.waitForSelector("#gate");
  assert.equal(await page.locator("#prompt").inputValue(),"");
  assert.doesNotMatch(await page.locator("body").textContent(),/Core Watch|Private draft|Checking sources/);
  await page.click("#unlock");
  await page.waitForSelector("#thread .investigation");
  app.status=403;app.authenticated=false;
  await app.refresh();
  await page.waitForSelector("#gate");
  assert.equal(await page.locator("#thread").textContent(),"");
  assert.equal(await page.evaluate(key=>sessionStorage.getItem(key),queueKey),null);
});

for(const width of [1280,390,320])test("investigation and private reviews at "+width+"px",async t=>{
  const mobile=width<600,app=await fixture(t,{width,height:width===320?568:820}),{page,data}=app;
  const start=turn("earlier-message","What changed today?","Two items need your review. Core Watch is checking the evidence on data availability.",null,"done",Date.now()-30000);
  start.reply.links=[{kind:"pulse",id:"",label:"Studio activity"},{kind:"outreach",id:"",label:"Outreach desk"}];
  data.conversation.push(start.owner,start.reply);
  const job=addInvestigation(data);
  data.preview_reviews=[{request_id:"preview-1",title:"A presentation awaiting review",attention_id:9,
    inbox_status:"open",preview_path:"/runs/"+other+"/episode/",run_id:other}];
  await app.start();
  await page.waitForSelector("#thread .investigation progress");
  assert.equal(await page.locator("#thread .investigation progress").getAttribute("value"),"2");
  assert.equal(await page.locator("#thread a[href='/#pulse']").count(),1);
  assert.equal(await page.locator("#thread a[href='/outreach/']").count(),1);
  assert.equal(await page.locator("a[href*='/outreach/?run=']").count(),0);
  assert.equal(await page.locator("#review-list h3").isVisible(),false);
  assert.equal(await page.locator("#work-list article").count(),1);
  for(const selector of ["#send","#investigate","#standup-shortcut"]){
    const rect=await page.locator(selector).boundingBox();
    assert.ok(rect.x>=0&&rect.x+rect.width<=width&&rect.y+rect.height<=page.viewportSize().height,selector+" stays in view");
  }
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),width);
  await app.snapshot("working-"+width);
  await page.fill("#prompt","Keep this draft while the answer updates");
  Object.assign(job,{status:"unresolved",detail:"Still unresolved. More independent evidence is needed.",progress:{done:4,total:4,stage:"Unresolved"}});
  data.standup.active=[];
  await app.refresh();
  await page.getByText("Still unresolved.",{exact:false}).first().waitFor();
  assert.equal(await page.locator("a[href*='/outreach/?run=']").count(),0);
  Object.assign(job,{status:"answered",detail:"The node checks the referenced commitment against the available data.",progress:{done:4,total:4,stage:"Answered"}});
  await app.refresh();
  await page.waitForSelector("#thread a[href='/outreach/?run="+run+"']");
  assert.match(await page.locator("#thread .investigation .body").first().textContent(),/node checks/);
  assert.equal(await page.locator("#prompt").inputValue(),"Keep this draft while the answer updates");
  await app.snapshot("answered-"+width);
  if(mobile)await page.click("#activity-toggle");
  await app.snapshot("activity-"+width);
  await page.click("#review-heading");
  await page.getByRole("button",{name:"Request changes"}).click();
  assert.equal(await page.locator("#investigate").isVisible(),false);
  await page.fill("#prompt","Make the diagram clearer");
  await app.snapshot("review-"+width);
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),width);
  await page.click("#send");
  await page.getByText("Received.").waitFor();
  assert.equal(app.posts.length,1);
  assert.equal(app.posts[0].text,"Revise preview [preview-1]: Make the diagram clearer");
  assert.equal(app.posts[0].investigate,undefined);
});

test("a saved request survives reload, preserving the next investigation and its request ID",async t=>{
  const app=await fixture(t),{page}=app;
  let first;
  app.send=async body=>{
    if(!first){first=turn(body.request_id,body.text,"",null,"responding");return {json:first};}
    return {json:turn(body.request_id,body.text,"Investigation accepted.")};
  };
  app.lookup=async()=>({json:{result:first}});
  await app.start();
  await page.fill("#prompt","First request");await page.press("#prompt","Enter");
  await page.waitForFunction(key=>JSON.parse(sessionStorage.getItem(key))?.[0]?.saved===true,queueKey);
  await page.fill("#prompt","What should we verify?");await page.click("#investigate");
  const stored=await page.evaluate(key=>JSON.parse(sessionStorage.getItem(key)),queueKey);
  assert.equal(stored.length,2);
  assert.equal(stored[0].text,undefined);
  assert.equal(stored[1].investigate,true);
  assert.equal(app.posts.length,1);
  await page.reload();
  await page.getByText("First request").waitFor();
  Object.assign(first.reply,{status:"done",text:"First answer."});
  await page.getByText("Investigation accepted.").waitFor();
  assert.equal(app.posts.length,2);
  assert.deepEqual(app.posts[1],{text:stored[1].text,request_id:stored[1].id,investigate:true});
  assert.equal(await page.evaluate(key=>sessionStorage.getItem(key),queueKey),null);
  assert.equal(await page.locator("#thread .chat-row").count(),4);
});

test("an interrupted investigation is checked first, replayed once and retried under its original ID",async t=>{
  const app=await fixture(t),{page}=app;
  app.send=async()=>null;
  await app.start();
  await page.fill("#prompt","Which evidence is missing?");
  await page.click("#investigate");
  await page.waitForSelector("#retry-message");
  assert.equal(app.posts.length,2);
  assert.deepEqual(app.posts[0],app.posts[1]);
  assert.ok(app.posts[0].investigate);
  assert.ok(app.lookups.includes(app.posts[0].request_id));
  app.send=async body=>({json:turn(body.request_id,body.text,"Answer recovered.")});
  await page.click("#retry-message");await page.getByText("Answer recovered.").waitFor();
  assert.deepEqual(app.posts[0],app.posts[2]);
  assert.equal(await page.locator("#thread .chat-row").count(),2);
});

test("queued follow-ups stay in send order when server acceptance is delayed",async t=>{
  const app=await fixture(t),{page}=app;
  const saved=new Map();
  app.send=async body=>{
    const result=turn(body.request_id,body.text,"",null,"responding",Date.now()+saved.size*15000);
    saved.set(body.text,result);
    return {json:result};
  };
  app.lookup=async id=>({json:{result:[...saved.values()].find(r=>r.owner.request_id===id)}});
  await app.start();
  const prompts=["Opening question","First follow-up","Second follow-up"];
  for(const text of prompts){await page.fill("#prompt",text);await page.press("#prompt","Enter");}
  await page.waitForFunction(key=>JSON.parse(sessionStorage.getItem(key))?.[0]?.saved===true,queueKey);
  Object.assign(saved.get(prompts[0]).reply,{status:"done",text:"First response."});
  await page.waitForFunction(key=>{
    const stored=JSON.parse(sessionStorage.getItem(key));
    return stored?.length===2&&stored[0].saved;
  },queueKey);
  assert.deepEqual(await page.locator("#thread .owner .body").allTextContents(),prompts);
  assert.deepEqual(app.posts.map(p=>p.text),prompts.slice(0,2));
});

test("a growing answer above the reader does not shift the visible turn",async t=>{
  const app=await fixture(t,{width:390,height:760}),{data,page}=app;
  const job=addInvestigation(data);
  for(let n=1;n<=12;n++){
    const result=turn("turn-"+n,"Follow-up "+n,"This is reply "+n+".",null,"done",Date.now()+n*1000);
    data.conversation.push(result.owner,result.reply);
  }
  await app.start();
  const followed=page.getByText("Follow-up 5");
  await followed.evaluate(el=>el.scrollIntoView({block:"center"}));
  await page.waitForSelector("#latest");
  const y=(await followed.boundingBox()).y;
  Object.assign(job,{status:"answered",detail:"Longer explanation. ".repeat(40),progress:{done:4,total:4,stage:"Answered"}});
  data.standup.active=[];
  await app.refresh();
  await page.waitForSelector("#thread a[href='/outreach/?run="+run+"']");
  assert.ok(Math.abs((await followed.boundingBox()).y-y)<2);
  assert.equal(await page.locator("#latest-label").textContent(),"New result");
  await page.click("#latest");
  assert.ok(await page.locator("#thread .investigation").evaluate(el=>{
    const rect=el.getBoundingClientRect(),thread=document.querySelector("#thread").getBoundingClientRect();
    return rect.top>=thread.top&&rect.top<thread.bottom;
  }));
  await page.click("#latest");
  await page.waitForSelector("#latest",{state:"hidden"});
  assert.ok(await page.locator("#thread").evaluate(host=>host.scrollHeight-host.clientHeight-host.scrollTop<2));
});

test("a long answer starts with its first line and stays put across an unchanged refresh",async t=>{
  const app=await fixture(t,{width:390,height:630}),{page}=app;
  app.send=async body=>({json:turn(body.request_id,body.text,"First line.\n"+"More explanation.\n".repeat(40))});
  await app.start();
  await page.fill("#prompt","Can you explain this?");
  await page.press("#prompt","Enter");
  await page.waitForSelector("#latest");
  const reply=page.locator("#thread .chat-row:not(.owner)");
  const top=(await page.locator("#thread").boundingBox()).y;
  const first=(await reply.boundingBox()).y;
  assert.ok(first>=top&&first-top<=20);
  await app.refresh();
  assert.equal((await reply.boundingBox()).y,first);
});

test("direct tools retain unsent forms, read receipts and link only released live work",async t=>{
  const app=await fixture(t,{width:390,height:820}),{data,page}=app;
  data.admin={capabilities:[{action:"add_note",title:"Add a note",arguments:{
    properties:{body:{type:"string"},source_ids:{type:"array"}},required:["body","source_ids"]}}],
    sources:[{title:"Test source",id:"reference"}],history:[]};
  data.standup.campaigns=[
    {id:run,mode:"openai",topic:"Approved lesson",status:"done"},
    {id:other,mode:"openai",topic:"Under revision",status:"done"}
  ];
  data.standup.editorial=[
    {run_id:run,decision:"release",status:"complete"},
    {run_id:other,decision:"revise",status:"complete"},
    {run_id:other,decision:"release",status:"complete"}
  ];
  await app.start();
  await page.fill("#prompt","Keep this conversation draft");
  await page.click("#activity-toggle");
  await page.click("#tools>summary");
  await page.waitForSelector("#standup-report a[href='/outreach/?run="+run+"']");
  assert.equal(await page.locator("a[href='/outreach/?run="+other+"']").count(),0);
  await page.selectOption("#tool-view","commission");
  await page.fill("#topic","What did the network change?");
  await app.refresh();
  await page.click("#submit-commission");
  await page.waitForSelector("#receipts .entry");
  assert.equal(app.operations[0].desk_id,desk.id);
  assert.equal(app.operations[0].topic,"What did the network change?");
  assert.equal(app.operations[0].mode,"openai");
  await page.selectOption("#tool-view","admin-panel");
  await page.selectOption("#admin-action","add_note");
  await page.fill("#admin-field-body","New observation");
  await page.getByRole("button",{name:"Add source"}).click();
  data.admin.sources.push({id:"new",title:"Another source"});
  await app.refresh();
  await page.click("#submit-admin");
  await page.waitForSelector("#admin-history article");
  assert.deepEqual(app.operations[1].arguments,{body:"New observation",source_ids:["reference"]});
  assert.ok(app.operations[0].request_id!==app.operations[1].request_id);
  await page.click("#activity-toggle");
  assert.equal(await page.inputValue("#prompt"),"Keep this conversation draft");
});

test("a private hold withdraws a cached answer even when the overview has dropped its turn",async t=>{
  const app=await fixture(t),{data,page}=app;
  let job;
  app.send=async body=>{
    job={...investigation(body.request_id),status:"answered",detail:"Previously visible finding."};
    const result=turn(body.request_id,body.text,"Queued.",job.id);
    result.commissions=[job];
    return {json:result};
  };
  await app.start();
  await page.fill("#prompt","Test question");
  await page.click("#investigate");
  await page.getByText("Previously visible finding.").waitFor();
  data.commissions=[{id:job.id,request_id:job.request_id,status:"withheld"}];
  await app.refresh();
  await page.getByText("Previously visible finding.").waitFor({state:"detached"});
  assert.equal(await page.locator("a[href*='/outreach/?run=']").count(),0);
  assert.equal(await page.locator("#results").isVisible(),false);
});

test("a burst of replies keeps campaign outreach links and only needs one final overview",async t=>{
  const app=await fixture(t),{page,data}=app;
  let release;
  const waiting=new Promise(resolve=>{release=resolve;});
  const prompts=["Prepare outreach for the campaign","Open the outreach desk","Show the campaign again"];
  const refs=[
    {kind:"outreach",id:run,run_id:run,label:"Prepare outreach"},
    {kind:"outreach",id:"",label:"Open outreach desk"},
    {kind:"outreach",id:other,label:"Open other campaign"}
  ];
  app.send=async body=>{
    const index=prompts.indexOf(body.text);
    if(index===0)await waiting;
    const result=turn(body.request_id,body.text,"Reply "+index);
    result.reply.links=[refs[index],{kind:"outreach",id:run+"?extra=1"},{kind:"outreach",id:run,run_id:other}];
    data.conversation.push(result.owner,result.reply);
    data.standup.counts.open_attention=index+3;
    return {json:result};
  };
  await app.start();
  for(const prompt of prompts){await page.fill("#prompt",prompt);await page.press("#prompt","Enter");}
  await page.fill("#prompt","Keep writing during delivery");
  release();
  await page.waitForFunction(()=>document.querySelector("#inbox-count").textContent==="5");
  assert.deepEqual(app.posts.map(p=>p.text),prompts);
  assert.equal(app.reads,2);
  assert.equal(await page.inputValue("#prompt"),"Keep writing during delivery");
  assert.deepEqual(await page.locator("#thread .owner .body").allTextContents(),prompts);
  assert.deepEqual(await page.locator("#thread .chat-row:not(.owner) .body").allTextContents(),["Reply 0","Reply 1","Reply 2"]);
  const links=await page.locator("#thread a").evaluateAll(items=>items.map(a=>[a.textContent,a.getAttribute("href")]));
  assert.deepEqual(links,[["Prepare outreach","/outreach/?run="+run],["Open outreach desk","/outreach/"],["Open other campaign","/outreach/?run="+other]]);
});

test("a status receipt supplies a new run link, older active previews and desk choices update in place",async t=>{
  const app=await fixture(t),{page,data}=app;
  data.desks=[desk,{...desk,id:"lab",name:"Lab"}];
  const job=addInvestigation(data);
  Object.assign(job,{status:"queued",run_id:null,progress:{done:0,total:4,stage:"Queued"}});
  data.standup.active=[];
  data.preview_reviews=Array.from({length:12},(_,i)=>({request_id:"closed-"+i,inbox_status:"resolved",preview_path:"/episodes/one-proof/"}));
  const active={request_id:"old-open",inbox_status:"open",title:"An earlier open preview",preview_path:"/episodes/one-proof/"};
  app.send=async body=>{
    const result=turn(body.request_id,body.text,"Here is the progress.",job.id);
    result.commissions=[{...job,run_id:run,status:"running",progress:{done:1,total:4,stage:"Checking sources"}}];
    result.reply.links=[{kind:"preview",id:active.request_id,label:"Review the original"}];
    return {json:result};
  };
  await app.start();
  await page.click("#tools>summary");
  await page.selectOption("#tool-view","commission");
  await page.fill("#topic","Draft a question for Core Watch");
  assert.equal(await page.inputValue("#desk"),desk.id);
  data.desks[0]={...desk,enabled:false};
  data.preview_reviews.push(active);
  await page.fill("#prompt","Where are we?");
  await page.click("#send");
  await page.waitForSelector("#review-heading");
  const reply=page.locator("#thread .chat-row:not(.owner)").last();
  assert.equal(await reply.locator("a[href='/?run="+run+"#runs']").count(),1);
  assert.equal(await reply.locator("a[href='/episodes/one-proof/']").count(),1);
  assert.equal(await page.inputValue("#topic"),"Draft a question for Core Watch");
  assert.equal(await page.inputValue("#desk"),"");
  assert.ok(await page.isDisabled("#submit-commission"));
  await page.selectOption("#desk","lab");
  assert.ok(await page.isEnabled("#submit-commission"));
  await page.click("#review-heading");
  assert.deepEqual(await page.locator("#review-list h3").allTextContents(),[active.title]);
  assert.equal(app.reads,2);
});

test("the manager opens exactly the draft set it prepared",async t=>{
  const app=await fixture(t),{page,data}=app;
  const setId="e".repeat(32);
  const result=turn("draft-link","Draft this for X and Instagram","I've queued the two local drafts.");
  const ref={kind:"outreach",id:run,run_id:run,set_id:setId,label:"View draft set"};
  result.reply.links=[ref,{...ref,set_id:setId+"?duplicate"},{...ref,id:"",run_id:""},{...ref,run_id:other}];
  data.conversation.push(result.owner,result.reply);
  await app.start();
  const anchors=page.locator("#thread a");
  await anchors.first().waitFor();
  assert.equal(await anchors.count(),1);
  assert.equal(await anchors.first().getAttribute("href"),"/outreach/?run="+run+"&set="+setId);
});

test("channel status opens that piece and channel settings open its local profile",async t=>{
  const app=await fixture(t),{page,data}=app;
  const setId="e".repeat(32);
  const result=turn("reddit-link","Show my Reddit draft","Open the local draft or edit the channel voice.");
  const ref={kind:"outreach",id:run,run_id:run,set_id:setId,channel:"reddit"};
  const profile={kind:"profiles",id:"",channel:"reddit"};
  result.reply.links=[ref,profile,{...ref,channel:"x&set=new"},{...profile,channel:"unknown"},{...profile,id:run}];
  data.conversation.push(result.owner,result.reply);
  await app.start();
  const anchors=page.locator("#thread a");
  await anchors.first().waitFor();
  assert.deepEqual(await anchors.evaluateAll(items=>items.map(a=>a.getAttribute("href"))),
    ["/outreach/?run="+run+"&set="+setId+"&channel=reddit","/profiles/?channel=reddit"]);
});

async function checkMobileComposer(page,allowance){
  assert.match(await page.innerText("#research-hint"),allowance);
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  for(const selector of ["#prompt","#send","#investigate","#research-hint"]){
    const rect=await page.locator(selector).boundingBox(),viewport=page.viewportSize();
    assert.ok(rect&&rect.x>=0&&rect.y>=0&&rect.x+rect.width<=viewport.width+1&&rect.y+rect.height<=viewport.height+1,
      selector+" must remain visible: "+JSON.stringify(rect));
  }
}

for(const provider of ["api","codex"])test("mobile billing for live research and draft commands on "+provider,async t=>{
  const app=await fixture(t,{width:320,height:568}),{page,data}=app;
  data.provider={provider,configured:true,available:true};
  const allowance=provider==="api"?/OpenAI API credits/:/your Codex plan/;
  await app.start();
  await page.fill("#prompt","Which commitment can a node check?");
  assert.match(await page.innerText("#research-hint"),/live research/i);
  await checkMobileComposer(page,allowance);
  await app.snapshot("cost-"+provider+"-568");
  await page.setViewportSize({width:320,height:360});
  await checkMobileComposer(page,allowance);
  await app.snapshot("cost-"+provider+"-360");
  await page.fill("#prompt","Draft this for X and Instagram");
  await checkMobileComposer(page,allowance);
  assert.match(await page.innerText("#research-hint"),/new drafts/i);
  assert.doesNotMatch(await page.innerText("#research-hint"),/\d+ planned model calls/);
  assert.equal(app.posts.length,0);
  await page.tap("#send");
  await page.getByText("Received.").waitFor();
  assert.equal(app.posts[0].investigate,undefined);
  await page.fill("#prompt","Investigate which blocks reference a commitment.");
  await checkMobileComposer(page,allowance);
  await page.tap("#investigate");
  await page.waitForFunction(()=>document.querySelectorAll("#thread .chat-row").length===4&&!document.querySelector("#thread .working"));
  assert.equal(app.posts[1].investigate,true);
  await page.tap("#activity-toggle");
  await page.click("#tools>summary");
  await page.selectOption("#tool-view","commission");
  assert.match(await page.innerText("#commission-hint"),allowance);
});

test("mobile allowance stays visible during recovery and follows provider changes without clearing text",async t=>{
  const app=await fixture(t,{width:320,height:360}),{page,data}=app;
  data.provider={provider:"codex",configured:false,available:false,auth:"checking"};
  app.send=async()=>({status:422,json:{error:"Invalid question."}});
  await app.start();
  await page.fill("#prompt","Investigate this");
  await checkMobileComposer(page,/your Codex plan/);
  await page.tap("#send");
  await page.waitForSelector("#retry-message");
  await page.fill("#prompt","Draft this for X and Instagram");
  await checkMobileComposer(page,/your Codex plan/);
  const latest=await page.locator("#latest").boundingBox();
  assert.ok(!latest||latest.y>=(await page.locator("#thread").boundingBox()).y);
  await app.snapshot("cost-retry-360");
  const thread=await page.locator("#thread").boundingBox();
  const failure=await page.locator("#thread").getByText("Invalid question.").boundingBox();
  assert.ok(failure.y>=thread.y-1&&failure.y+failure.height<=thread.y+thread.height+1);
  data.provider={provider:"api",configured:true,available:false};
  await app.refresh();
  await checkMobileComposer(page,/OpenAI API credits/);
  assert.equal(await page.inputValue("#prompt"),"Draft this for X and Instagram");
  assert.equal(app.posts.length,1);
});

test("Manager keeps a high-level answer, optional readings and local profile links", async t=>{
  const app=await fixture(t,{width:390}),{page,data}=app;
  const report=turn("network-10","Is zkSYS idle?",
    "The zkSYS testnet RPC is responding at block 12,003. I can’t confirm if the sequencer is idle.\n\n"+
    "Last check at 2026-12-15 03:00 UTC.\nBlock production unconfirmed.");
  report.reply.links=[{kind:"pulse",id:"",scope:"operations"}];
  const setup=turn("setup-11","Can I add a recurring contributor?","Choose a name and the channels.");
  setup.reply.links=[{kind:"profiles",id:"",contributor_id:"new"},{kind:"audience",id:""},
    {kind:"profiles",id:"",contributor_id:"missing"},
    {kind:"columns",id:"",contributor_id:"a".repeat(32)},
    {kind:"contributors",view:"ideas",id:"a".repeat(32)},
    {kind:"contributors",view:"channels",contributor_id:"b".repeat(32)},
    {kind:"contributors",view:"ideas",id:"c".repeat(32),contributor_id:"d".repeat(32)},
    {kind:"contributors",view:"accounts",id:"a".repeat(32)}];
  data.conversation.push(report.owner,report.reply,setup.owner,setup.reply);
  await app.start();
  const fold=page.locator("#thread details.readings");
  assert.match(await page.innerText("#thread"),/I can’t confirm/);
  assert.match(await fold.innerText(),/03:00 UTC/);
  assert.equal(await fold.locator("p").isVisible(),false);
  await fold.locator("summary").click();
  await app.refresh();
  assert.match(await fold.innerText(),/Block production unconfirmed/);
  assert.equal(await page.locator('#thread a[href="/profiles/?contributor=new"]').count(),1);
  assert.equal(await page.locator('#thread a[href^="/columns/?contributor="]').count(),1);
  assert.deepEqual(await page.locator('#thread a[href^="/contributors/"]').evaluateAll(nodes=>nodes.map(n=>n.getAttribute("href"))),[
    "/contributors/?contributor="+"a".repeat(32)+"&view=ideas",
    "/contributors/?contributor="+"b".repeat(32)+"&view=channels"
  ]);
  assert.equal(await page.locator('#thread a[href^="/profiles/"]').count(),1);
  assert.equal(await page.locator('#thread a[href="/audience/"]').count(),1);
});
