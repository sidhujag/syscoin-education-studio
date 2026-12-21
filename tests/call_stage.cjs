// The same text-only canvas in the private player and the Meet video surface.
// Local fixtures, a real canvas video and local playback. No network or devices.
const {after,before,test}=require("node:test");
const assert=require("node:assert/strict");
const path=require("node:path");
const {readFileSync}=require("node:fs");
const {chromium}=require("playwright-core");
const {headers}=require("../vercel.json");
const site="https://stage.example.invalid",shots=process.env.STUDIO_TEST_SHOTS;
const deck={title:"Your first project",steps:[
  {title:"Start with one goal",text:"Write a short goal. Invite a reviewer, then agree on a way to measure progress.",
    visual:"flow",items:["Choose a goal","Invite a reviewer","Agree on a test"]},
  {title:"Try the change",text:"Check the result in a scratch folder. Compare it to the goal.",
    visual:"code",items:["const count = 2","const goal = 3","count >= goal"]},
  {title:"Review the evidence",text:"Keep both the result and how you measured it.",
    items:["What changed?","What did you observe?","What is still unclear?"]}
]};
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(()=>browser?.close());
const button=(p,name)=>p.getByRole("button",{name,exact:true});
const shot=(p,name)=>shots&&p.screenshot({path:path.join(shots,"stage-"+name+".png"),fullPage:true});

async function mount(t,width=390){
  const p=await browser.newPage({viewport:{width,height:740},offline:true,serviceWorkers:"block",hasTouch:width<600});
  const errors=[],requests=[];
  p.setDefaultTimeout(3500);
  p.on("pageerror",e=>errors.push(e.message));
  t.after(async()=>{
    await p.close();
    assert.deepEqual(errors,[]);
    assert.deepEqual(requests,[]);
  });
  await p.route("**/*",route=>{
    const req=route.request(),u=new URL(req.url());
    if(req.method()!=="GET"||u.origin!==site||!["/","/stage.js","/stage.css","/style.css"].includes(u.pathname)){
      requests.push(req.url());return route.abort();
    }
    const policy=Object.fromEntries(headers.filter(r=>new RegExp("^"+r.source+"$").test(u.pathname))
      .flatMap(r=>r.headers.map(h=>[h.key,h.value])));
    if(u.pathname==="/")return route.fulfill({contentType:"text/html",headers:policy,body:'<!doctype html><meta charset="utf-8">'+
      '<link rel="stylesheet" href="/style.css"><link rel="stylesheet" href="/stage.css">'+
      '<div id="controls"></div><div id="stage" hidden></div><textarea aria-label="Draft"></textarea>'});
    return route.fulfill({path:path.join(__dirname,"../portal",u.pathname),headers:policy});
  });
  await p.goto(site);
  await p.evaluate(async()=>{
    const {createStage,parseDeck,drawStep}=await import("./stage.js");
    window.parseDeck=parseDeck;window.drawStep=drawStep;
    window.changes=[];
    window.player=createStage(document.querySelector("#stage"),{
      controls:document.querySelector("#controls"),onChange:s=>changes.push(s.active)
    });
  });
  return p;
}

test("Shared renderer accepts bounded steps and sends no data, markup or actions",async t=>{
  const p=await mount(t);
  const result=await p.evaluate(d=>{
    const one=d.steps[0],demo=step=>({title:"Guide",steps:[{...one,...step}]});
    const invalid=[null,{},[],{title:"",steps:[one]},{...d,title:"x".repeat(81)},
      {...d,steps:[]},{...d,steps:Array(11).fill(one)},demo({title:"x".repeat(65)}),
      demo({text:"x".repeat(241)}),demo({text:" \n "}),demo({text:43}),demo({items:[null]}),
      demo({items:Array(5).fill("x")}),demo({items:["z".repeat(37)]}),demo({visual:"url"})];
    const safe=parseDeck({...demo({title:"<img src='/never'>",href:"/never"}),target:"/never"});
    const c=document.createElement("canvas");c.width=1280;c.height=720;
    const ctx=c.getContext("2d");
    drawStep(ctx,safe,0,0);
    const first=c.toDataURL();
    drawStep(ctx,safe,0,0.9);
    player.offer(safe);document.querySelector(".stage-toggle").click();
    return {rejected:invalid.every(obj=>!parseDeck(obj)),keys:Object.keys(safe.steps[0]),
      animated:c.toDataURL()!==first,caption:document.querySelector("article strong").textContent,
      executable:document.querySelectorAll("img,iframe,script").length};
  },deck);
  assert.deepEqual(result,{rejected:true,keys:["title","text","visual","items"],
    animated:true,caption:"<img src='/never'>",executable:0});
});

for(const width of [320,390,1040]){
  test("Walkthrough "+width+" · consent, stepping, seeking, new offer, stop and teardown",async t=>{
    const p=await mount(t,width);
    await p.locator("textarea").fill("Keep typing");
    await p.evaluate(d=>player.offer(d),deck);
    assert.equal(await p.locator("#stage").isVisible(),false);
    assert.equal(await p.evaluate(()=>document.activeElement.tagName),"TEXTAREA");
    await button(p,"View walkthrough").click();
    assert.equal(await p.locator("input[type=range]").inputValue(),"0");
    assert.equal(await p.locator("article").isVisible(),width<540);
    await shot(p,"flow-"+width);
    if(width<540)await button(p,"Show slide").click();
    assert.equal(await p.locator("canvas").isVisible(),true);
    await shot(p,"slide-"+width);
    await button(p,"Next").click();
    assert.equal(await p.locator("input[type=range]").inputValue(),"8");
    await button(p,"Read step").click();
    assert.deepEqual(await p.locator("article .code li").allTextContents(),deck.steps[1].items);
    await shot(p,"code-"+width);
    await button(p,"Play").click();
    await p.waitForFunction(()=>Number(document.querySelector("input[type=range]").value)>8);
    await button(p,"Pause").click();
    await p.locator("input[type=range]").press("End");
    assert.equal(await p.locator("input[type=range]").inputValue(),"24");
    await button(p,"Previous").click();
    await p.evaluate(d=>player.offer(d),deck);
    assert.equal(await p.locator("input[type=range]").inputValue(),"8");
    await p.locator("textarea").focus();
    await p.evaluate(d=>player.offer({...d,title:"Another",steps:[d.steps[2]]}),deck);
    assert.equal(await p.evaluate(()=>document.activeElement.tagName),"TEXTAREA");
    assert.equal(await p.locator("article strong").textContent(),deck.steps[1].title);
    await button(p,"Open new walkthrough").click();
    assert.equal(await p.locator("article strong").textContent(),deck.steps[2].title);
    assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth),width);
    await button(p,"Stop").click();
    assert.equal(await p.locator("#stage").isVisible(),false);
    assert.equal(await p.evaluate(()=>document.activeElement.textContent),"View walkthrough");
    assert.deepEqual(await p.evaluate(()=>changes),[true,false]);
    assert.deepEqual(await p.evaluate(d=>{player.destroy();return [player.offer(d),player.active];},deck),[false,false]);
    assert.equal(await p.locator("textarea").inputValue(),"Keep typing");
    assert.equal(await p.locator("#controls > *, #stage > *").count(),0);
  });
}

test("Idle withdrawal removes the offer and missing capture leaves the walkthrough playable",async t=>{
  const p=await mount(t);
  await p.evaluate(d=>{
    player.offer(d);
    player.offer(null);
    player.canvas.captureStream=undefined;
  },deck);
  await button(p,"View a clip").click();
  assert.equal(await p.locator(".stage-empty").isVisible(),true);
  assert.equal(await p.locator("article").isVisible(),false);
  await p.evaluate(d=>player.offer(d),deck);
  await button(p,"Create video").click();
  assert.match(await p.getByRole("status").textContent(),/couldn’t create/);
  await button(p,"Play").click();
  await p.waitForFunction(()=>Number(document.querySelector("input[type=range]").value)>0);
  await button(p,"Stop").click();
  assert.equal(await p.locator("a[href]").count(),0);
});

test("Withdrawal, hidden tab, unsupported recorder and interrupted export leave the call usable",async t=>{
  const p=await mount(t);
  await p.evaluate(d=>{
    window.tracks=[];
    const capture=HTMLCanvasElement.prototype.captureStream;
    HTMLCanvasElement.prototype.captureStream=function(fps){
      const stream=capture.call(this,fps);tracks.push(...stream.getTracks());return stream;
    };
    player.offer(d);
  },deck);
  await button(p,"View walkthrough").click();
  await button(p,"Create video").click();
  await button(p,"Cancel video").click();
  await button(p,"Create video").click();
  await p.evaluate(()=>document.dispatchEvent(new Event("visibilitychange")));
  assert.match(await p.getByRole("status").textContent(),/cancelled/);
  await button(p,"Create video").click();
  await p.evaluate(()=>player.offer(null));
  assert.equal(await p.locator("canvas").isVisible(),false);
  assert.equal(await p.locator("#stage").isVisible(),false);
  assert.equal(await p.locator("article").textContent(),"");
  await p.evaluate(d=>{player.offer(d);window.savedRecorder=MediaRecorder;window.MediaRecorder=undefined;},deck);
  await button(p,"View walkthrough").click();
  await button(p,"Create video").click();
  assert.match(await p.getByRole("status").textContent(),/couldn’t create/);
  await p.evaluate(()=>window.MediaRecorder=savedRecorder);
  await button(p,"Create video").click();
  await p.evaluate(()=>player.destroy());
  assert.deepEqual(await p.evaluate(()=>tracks.map(track=>[track.kind,track.readyState])),
    Array(4).fill(["video","ended"]));
  assert.equal(await p.locator("a[href]").count(),0);
});

test("A generated tutorial is a playable, silent 720p video and stays local on clip selection",async t=>{
  const p=await mount(t);
  await button(p,"View a clip").click();
  await p.locator("input[type=file]").setInputFiles({name:"bad.webm",mimeType:"video/webm",buffer:Buffer.from("invalid")});
  await p.getByText(/could not play/).waitFor();
  await p.evaluate(d=>player.offer({...d,steps:[d.steps[0]]}),deck);
  await button(p,"Create video").click();
  assert.equal(await button(p,"Pause").isEnabled(),false);
  assert.equal(await button(p,"Choose clip").isEnabled(),false);
  const link=p.getByRole("link",{name:"Download video"});
  await link.waitFor({timeout:15000});
  await shot(p,"download");
  const [event]=await Promise.all([p.waitForEvent("download"),link.click()]);
  assert.match(event.suggestedFilename(),/^studio-walkthrough\.(webm|mp4)$/);
  const dest=await event.path();
  if(shots)await event.saveAs(path.join(shots,event.suggestedFilename()));
  const buffer=readFileSync(dest);
  assert.ok(buffer.length>1024);
  await p.locator("input[type=file]").setInputFiles({name:event.suggestedFilename(),
    mimeType:event.suggestedFilename().endsWith("webm")?"video/webm":"video/mp4",buffer});
  const video=p.locator("video");
  await p.waitForFunction(()=>document.querySelector("video")?.readyState>=2);
  assert.deepEqual(await video.evaluate(v=>[v.videoWidth,v.videoHeight,v.paused,v.muted,
    v.src.startsWith("blob:"),v.disableRemotePlayback]),[1280,720,true,true,true,true]);
  await video.evaluate(v=>v.play());
  await p.waitForFunction(()=>document.querySelector("video").currentTime>0.15);
  assert.deepEqual(await video.evaluate(v=>{
    const stream=v.captureStream();
    const kinds=stream.getTracks().map(track=>track.kind);
    for(const track of stream.getTracks())track.stop();
    return kinds;
  }),["video"]);
  await shot(p,"playback");
  await button(p,"Back 10 s").click();
  await p.evaluate(()=>{window.oldClip=document.querySelector("video");player.offer(null);});
  assert.equal(await video.isVisible(),true);
  await p.evaluate(d=>player.offer(d),deck);
  assert.equal(await video.isVisible(),true);
  await button(p,"Open walkthrough").click();
  assert.deepEqual(await p.evaluate(()=>[oldClip.paused,oldClip.hasAttribute("src"),oldClip.isConnected]),
    [true,false,false]);
  assert.equal(await p.locator("article strong").textContent(),deck.steps[0].title);
  await button(p,"Stop").click();
  assert.equal(await p.locator("video,a[href]").count(),0);
});

test("Studio clip · opening Present is not permission to fetch, play or replace the current item",async t=>{
  const p=await mount(t,320);
  const body=await require("./stage_clip.js")(browser,"private-paper");
  const reads=[];
  await p.route(site+"/clips/paper.webm",route=>{
    reads.push(route.request().method());
    return route.fulfill({body,contentType:"video/webm"});
  });
  assert.equal(await p.evaluate(d=>{
    const invalid=[{clip:1},{clip:["paper"]},{clip:"paper",src:"paper"},{...d,clip:"paper"},
      ...["","../paper","1paper","paper.webm","paper?x","UP","a".repeat(41)].map(clip=>({clip}))];
    return invalid.every(raw=>!player.offer(raw))&&player.offer({clip:"paper"});
  },deck),true);
  await button(p,"View shared clip").tap();
  assert.equal(await p.locator("video").count(),0);
  await shot(p,"studio-offer");
  const target=await button(p,"Play clip · paper").boundingBox();
  await p.mouse.move(target.x+10,target.y+10);
  await p.mouse.down();
  await p.evaluate(()=>player.offer({clip:"other"}));
  await p.mouse.up();
  assert.equal(await p.locator("video").count(),0);
  await p.evaluate(()=>player.offer({clip:"paper"}));
  assert.deepEqual(reads,[]);
  await button(p,"Play clip · paper").press("Enter");
  await p.waitForFunction(()=>document.querySelector("video")?.currentTime>0.1);
  const video=p.locator("video");
  assert.deepEqual(await video.evaluate(v=>{
    window.current=v;
    const stream=v.captureStream(),kinds=stream.getTracks().map(t=>t.kind);
    for(const t of stream.getTracks())t.stop();
    return [v.videoWidth,v.videoHeight,v.controls,v.muted,v.disableRemotePlayback,v===document.activeElement,kinds];
  }),[1280,720,true,true,true,true,["video"]]);
  await shot(p,"studio-playback");
  await button(p,"Back 10 s").tap();
  await p.locator("textarea").fill("Keep this draft");
  await p.evaluate(d=>{player.offer({clip:"paper"});player.offer(d);},deck);
  assert.equal(await video.evaluate(v=>v===current),true);
  assert.equal(await p.evaluate(()=>document.activeElement.tagName),"TEXTAREA");
  await button(p,"Open walkthrough").tap();
  assert.deepEqual(await p.evaluate(()=>[current.paused,current.hasAttribute("src"),current.isConnected]),[true,false,false]);
  await p.evaluate(()=>player.offer({clip:"paper"}));
  assert.deepEqual(reads,["GET"]);
  await button(p,"Play clip · paper").tap();
  await p.waitForFunction(()=>document.querySelector("video")?.readyState>=2);
  await p.evaluate(()=>{window.current=document.querySelector("video");player.offer(null);});
  assert.deepEqual(await p.evaluate(()=>[current.paused,current.hasAttribute("src"),player.active]),[true,false,false]);
  assert.equal(await p.locator("textarea").inputValue(),"Keep this draft");
});

test("Published clips · load timeout and duration limit leave an explicit choice",async t=>{
  const p=await mount(t);
  let release;
  const held=new Promise(resolve=>{release=resolve;});
  await p.route(site+"/clips/paper.webm",async route=>{await held;await route.abort();});
  await p.clock.install();
  await p.evaluate(()=>player.offer({clip:"paper"}));
  await button(p,"View shared clip").click();
  const play=button(p,"Play clip · paper");
  await play.click();
  await p.clock.fastForward(8001);
  assert.equal(await p.locator("video").count(),0);
  assert.match(await p.locator(".stage-notice").textContent(),/unavailable/);
  await play.click();
  const result=await p.locator("video").evaluate(v=>{
    for(const value of [80,81]){
      Object.defineProperty(v,"duration",{configurable:true,value});
      v.dispatchEvent(new Event("durationchange"));
      if(value===80&&!v.isConnected)return "early";
    }
    return [v.isConnected,v.hasAttribute("src")];
  });
  assert.deepEqual(result,[false,false]);
  assert.match(await p.locator(".stage-notice").textContent(),/exceeds 80 seconds/);
  release();
});

test("Studio clip · load failure allows manual retry, withdrawal cancels the pending load",async t=>{
  const p=await mount(t);
  let reads=0;
  await p.route(site+"/clips/demo.webm",route=>{
    if(++reads===1)return route.fulfill({status:404,body:""});
    return route.fulfill({contentType:"video/webm",body:"not a movie"});
  });
  await button(p,"View a clip").click();
  await p.evaluate(()=>player.offer({clip:"demo"}));
  const play=button(p,"Play clip · demo");
  await play.click();
  await p.getByText(/Studio clip is unavailable/).waitFor();
  assert.equal(reads,1);
  assert.equal(await p.locator("video").count(),0);
  await play.click();
  await p.getByText(/Studio clip is unavailable/).waitFor();
  assert.equal(reads,2);
  let release;
  const held=new Promise(resolve=>{release=resolve;});
  await p.route(site+"/clips/held.webm",async route=>{await held;await route.abort();});
  const received=p.waitForRequest(site+"/clips/held.webm");
  await p.evaluate(()=>player.offer({clip:"held"}));
  await button(p,"Play clip · held").click();
  await received;
  await p.evaluate(()=>player.offer(null));
  release();
  assert.equal(await p.locator("video").count(),0);
  await button(p,"View a clip").click();
  assert.equal(await p.locator(".stage-notice").textContent(),"");
});
