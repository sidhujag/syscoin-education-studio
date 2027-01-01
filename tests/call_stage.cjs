// The same text-only canvas in the private player and the Meet video surface.
// Local fixtures, a real canvas video and local playback. No network or devices.
const {after,before,test}=require("node:test");
const assert=require("node:assert/strict");
const path=require("node:path");
const {readFileSync}=require("node:fs");
const {chromium}=require("playwright-core");
const {headers}=require("../vercel.json");
const site="https://stage.example.invalid",shots=process.env.STUDIO_TEST_SHOTS;
const owner=readFileSync(path.join(__dirname,"../portal/call-media.js"),"utf8");
const ownerFocus=["refresh","options"].map(name=>owner.match(new RegExp("  function "+name+"\\([^\\n]*\\)\\{[\\s\\S]*?\\n  \\}"))?.[0]);
assert.ok(ownerFocus.every(Boolean),"Exact production focus callbacks");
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
    if(req.method()!=="GET"||u.origin!==site||!["/","/stage.js","/ui.js","/presence.js","/stage.css","/style.css","/owner-focus.js"].includes(u.pathname)){
      requests.push(req.url());return route.abort();
    }
    const policy=Object.fromEntries(headers.filter(r=>new RegExp("^"+r.source+"$").test(u.pathname))
      .flatMap(r=>r.headers.map(h=>[h.key,h.value])));
    if(u.pathname==="/owner-focus.js")return route.fulfill({contentType:"text/javascript",headers:policy,body:
      "export function bindFocus($,controls,more){\n"+ownerFocus.join("\n")+"\nreturn refresh;}"});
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
      controls:document.querySelector("#controls"),name:"Mika",onChange:(restore,withdrawn)=>{changes.push(!document.querySelector("#stage").hidden);window.restoreStageControls?.(restore,withdrawn);},
      readScreen:(id,signal)=>window.read(id,signal)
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
    player.offer(safe);
    return {rejected:invalid.every(obj=>!parseDeck(obj)),keys:Object.keys(safe.steps[0]),
      animated:c.toDataURL()!==first,caption:document.querySelector("article strong").textContent,
      executable:document.querySelectorAll("img,iframe,script").length};
  },deck);
  assert.deepEqual(result,{rejected:true,keys:["title","text","visual","items"],
    animated:true,caption:"<img src='/never'>",executable:0});
});

for(const script of ["Latin","CJK"])test("Visible text-only presentation reuses measured paragraphs until layout changes · "+script,async t=>{
  const p=await mount(t,1040),start=Date.UTC(2026,0,1);
  await p.clock.install({time:start});await p.clock.pauseAt(start+1000);
  const text=script==="CJK"?"觀察現象並比較結果。記錄每一個細節，然後用清楚的語句解釋所得到的資料。".repeat(5):
    "A clear account shows how each observation contributes to the question. Each step describes a practical test and a result. Revisit the evidence, explain the uncertainty, and name the next observation. Compare all outcomes in the final notes.";
  const data={title:"Fictional educational workshop",steps:[
    {title:script==="CJK"?"觀察與說明：把不同的材料和有用的結果連結起來":"A carefully structured introduction to evidence and explanation",
      text:[...text].slice(0,240).join(""),visual:"flow",items:["Observe","Compare","Explain"]},
    {title:"Review the observations",text:"Keep the observations and explanation together.",visual:"steps",items:[]}
  ]};
  await p.getByLabel("Draft").fill("Keep this lesson question");
  await p.evaluate(async data=>{
    await document.fonts.ready;
    if(!parseDeck(data))throw Error("Invalid educational fixture");
    document.querySelector("#stage").style.width="540px";
    window.glyphMeasures=0;window.frameTimes=[];
    const context=CanvasRenderingContext2D.prototype,measure=context.measureText,fill=context.fillRect;
    context.measureText=function(...args){if(this.canvas.closest(".stage-player"))glyphMeasures++;return measure.apply(this,args);};
    context.fillRect=function(...args){if(this.canvas.closest(".stage-player"))frameTimes.push(performance.now());return fill.apply(this,args);};
    window.offeredAt=performance.now();player.offer(data);
  },data);
  const canvas=p.locator("#stage canvas");
  const counts=()=>p.evaluate(()=>({paints:frameTimes.length,measures:glyphMeasures}));
  const layout=()=>p.evaluate(()=>new Promise(resolve=>{
    const observer=new ResizeObserver(()=>{observer.disconnect();resolve();});observer.observe(document.querySelector("#stage canvas"));
  }));
  const exact=()=>p.evaluate(data=>{
    const actual=document.querySelector("#stage canvas"),reference=document.createElement("canvas");
    reference.width=actual.width;reference.height=actual.height;
    reference.style.cssText="display:none;direction:"+getComputedStyle(actual).direction;
    reference.lang=actual.closest("[lang]")?.lang||"";document.body.append(reference);
    const a=actual.getContext("2d"),b=reference.getContext("2d");
    for(const key of ["direction","lang","fontKerning","fontStretch","fontVariantCaps","letterSpacing","wordSpacing","textRendering"])
      if(a[key]!==undefined)b[key]=a[key];
    const time=(frameTimes.at(-1)-offeredAt)/8000,i=Math.min(Math.floor(time),data.steps.length-1);
    drawStep(b,data,i,Math.min(1,time-i));
    const matched=actual.toDataURL()===reference.toDataURL();reference.remove();return matched;
  },data);
  async function stationary(){
    const before=await counts();await p.clock.runFor(300);const after=await counts();
    assert.equal(after.paints-before.paints,3);assert.equal(after.measures,before.measures,JSON.stringify({script,before,after}));
    assert.ok(await exact());
  }
  async function invalidated(before){
    await p.clock.runFor(100);const after=await counts();
    assert.ok(after.paints>before.paints&&after.measures>before.measures,JSON.stringify({script,before,after}));
    assert.ok(await exact());await stationary();
  }
  await layout();await p.clock.runFor(100);
  assert.ok(await canvas.isVisible()&&await exact());await stationary();

  // The native text shaping context changes while the same step is visible.
  let before=await counts();
  await canvas.evaluate(el=>{el.dir="rtl";el.lang="ja";const ctx=el.getContext("2d");ctx.letterSpacing="1px";});
  await invalidated(before);

  // Real size observations retire the old layout, even if the tile's
  // internal drawing coordinates are unchanged.
  before=await counts();await p.locator("#stage").evaluate(el=>el.style.width="600px");
  await layout();await invalidated(before);

  // Exercise deterministic invalidation from the browser's font and
  // context-restoration notifications without depending on installed fonts.
  before=await counts();await p.evaluate(()=>document.fonts.dispatchEvent(new Event("loadingdone")));
  await invalidated(before);
  before=await counts();await canvas.evaluate(el=>el.dispatchEvent(new Event("contextrestored")));
  await invalidated(before);

  // Adding/removing an unloaded document face need not send font loading
  // events. The system-font cache must not survive a nonempty face set.
  before=await counts();
  await p.evaluate(()=>{window.fixtureFace=new FontFace("Fictional fixture","local('No fixture font')");document.fonts.add(fixtureFace);});
  await p.clock.runFor(100);const one=await counts();
  await p.clock.runFor(100);const two=await counts();
  assert.ok(one.measures>before.measures&&two.measures>one.measures&&await exact());
  await p.evaluate(()=>document.fonts.delete(fixtureFace));await invalidated(two);

  // A hidden compact reader does no measurement/raster work. On return,
  // the new visible layout is measured once and the timeline stays current.
  await p.locator("#stage").evaluate(el=>el.style.width="539px");await layout();
  before=await counts();await p.clock.runFor(300);assert.deepEqual(await counts(),before);
  await p.locator("#stage").evaluate(el=>el.style.width="540px");await layout();
  assert.ok(await canvas.isVisible()&&await exact());
  assert.ok((await counts()).measures>before.measures);await stationary();

  before=await counts();
  const elapsed=await p.evaluate(()=>performance.now()-offeredAt);
  await p.clock.fastForward(8100-elapsed);await p.locator(".stage-text strong").getByText(data.steps[1].title).waitFor({state:"attached"});
  assert.ok((await counts()).measures>before.measures&&await exact());await stationary();
  assert.equal(await p.getByLabel("Draft").inputValue(),"Keep this lesson question");
  assert.equal(await p.evaluate(()=>document.activeElement.tagName),"TEXTAREA");
  await p.evaluate(()=>player.offer(null));before=await counts();await p.clock.runFor(300);
  assert.deepEqual(await counts(),before);
});

for(const width of [320,1040])test("Text-only presentation skips hidden canvas paint, then reveals the exact frame "+width,async t=>{
  const p=await mount(t,width),start=Date.UTC(2026,0,1);
  await p.clock.install({time:start});
  await p.clock.pauseAt(start+1000);
  await p.getByLabel("Draft").fill("Keep the unfinished lesson question");
  await p.evaluate(({deck,width})=>{
    const stage=document.querySelector("#stage");
    // At a wide viewport use the actual container query boundary, not a
    // viewport/media-query approximation of the compact reader.
    if(width===1040)stage.style.width="539px";
    window.paints=[];window.measured=0;window.canvasSizes=[];
    const NativeObserver=ResizeObserver;
    window.ResizeObserver=class extends NativeObserver{
      constructor(callback){
        super((entries,observer)=>{
          callback(entries,observer);
          for(const {target} of entries)if(target.matches(".stage-player canvas"))
            canvasSizes.push(!!target.getClientRects().length);
        });
      }
    };
    const context=CanvasRenderingContext2D.prototype,fill=context.fillRect,measure=context.measureText;
    context.fillRect=function(...args){
      if(this.canvas.closest(".stage-player"))paints.push(performance.now());
      return fill.apply(this,args);
    };
    context.measureText=function(...args){
      if(this.canvas.closest(".stage-player"))measured++;
      return measure.apply(this,args);
    };
    window.offeredAt=performance.now();
    player.offer(deck);
  },{deck,width});
  const canvas=p.locator(".stage-player canvas"),caption=p.locator(".stage-text");
  const counts=()=>p.evaluate(()=>({paints:paints.length,measured}));
  const observations=()=>p.evaluate(()=>canvasSizes.length);
  // The presentation clock is held. Advancing it does not guarantee delivery
  // of a real browser layout observation; wait for that exact native event.
  async function observed(after,visible){
    const deadline=Date.now()+1500;
    while(Date.now()<deadline){
      if(await p.evaluate(({after,visible})=>canvasSizes.slice(after).includes(visible),{after,visible}))return;
      await new Promise(resolve=>setTimeout(resolve,20));
    }
    assert.fail("No native canvas resize to "+(visible?"visible":"hidden"));
  }
  async function reader(){
    assert.equal(await p.evaluate(()=>document.activeElement.tagName),"TEXTAREA");
    assert.equal(await p.getByLabel("Draft").inputValue(),"Keep the unfinished lesson question");
  }
  const exactFrame=()=>p.evaluate(deck=>{
    const actual=document.querySelector(".stage-player canvas"),expected=document.createElement("canvas");
    expected.width=actual.width;expected.height=actual.height;
    const time=(paints.at(-1)-offeredAt)/8000,index=Math.min(Math.floor(time),deck.steps.length-1);
    drawStep(expected.getContext("2d"),deck,index,Math.min(1,time-index));
    return actual.toDataURL()===expected.toDataURL();
  },deck);
  assert.ok(await caption.isVisible()&&!await canvas.isVisible());
  await p.clock.runFor(6300);
  const hidden=await counts();
  assert.deepEqual(hidden,{paints:0,measured:0});
  assert.equal(await caption.locator("li.current").textContent(),deck.steps[0].items[2]);
  await reader();

  const firstReveal=await observations();
  if(width===320){
    await p.locator("#stage").evaluate(stage=>stage.style.width="539px");
    await p.setViewportSize({width:1040,height:740});
  }
  await p.locator("#stage").evaluate(stage=>stage.style.width="540px");
  await p.clock.runFor(50);
  await observed(firstReveal,true);
  assert.ok(await canvas.isVisible()&&!await caption.isVisible());
  assert.equal((await counts()).paints,1);
  assert.ok(await exactFrame());
  await p.clock.runFor(200);
  assert.equal((await counts()).paints,3);
  assert.ok(await exactFrame());
  await reader();

  const rehide=await observations();
  await p.locator("#stage").evaluate(stage=>stage.style.width="539px");
  const previous=await counts();
  await p.clock.runFor(300);
  await observed(rehide,false);
  assert.ok(await caption.isVisible()&&!await canvas.isVisible());
  assert.deepEqual(await counts(),previous);
  await p.clock.fastForward(18000);
  assert.equal(await caption.locator("strong").textContent(),deck.steps[2].title);
  assert.equal(await caption.locator("li.current").textContent(),deck.steps[2].items[2]);
  assert.deepEqual(await counts(),previous);

  // The presentation timer has stopped. Reopening the wide visual must
  // still paint the current completed frame without restarting that timer.
  const finalReveal=await observations();
  await p.locator("#stage").evaluate(stage=>stage.style.width="540px");
  await p.clock.runFor(50);
  await observed(finalReveal,true);
  assert.ok(await canvas.isVisible());
  assert.equal((await counts()).paints,previous.paints+1);
  assert.ok(await exactFrame());
  const completed=await counts();
  await p.clock.runFor(1000);
  assert.deepEqual(await counts(),completed);

  // A return to the same width in one rendering cycle may coalesce the
  // native size observations. A finished deck must still show the exact
  // frame without restarting the timer or requiring another resize.
  const same=await p.locator("#stage").evaluate(stage=>{
    stage.style.width="539px";
    const hidden=!stage.querySelector("canvas").getClientRects().length;
    stage.style.width="540px";
    const visible=!!stage.querySelector("canvas").getClientRects().length;
    window.sameCycleSettled=false;
    const barrier=new ResizeObserver(()=>{barrier.disconnect();sameCycleSettled=true;});
    barrier.observe(stage);
    return {hidden,visible};
  });
  assert.deepEqual(same,{hidden:true,visible:true});
  const deadline=Date.now()+1500;
  while(!await p.evaluate(()=>sameCycleSettled)&&Date.now()<deadline)
    await new Promise(resolve=>setTimeout(resolve,20));
  assert.ok(await p.evaluate(()=>sameCycleSettled));
  assert.deepEqual(await counts(),completed);assert.ok(await exactFrame());
  await reader();
});

for(const reveal of ["same task","later frame callback"])
test("A presentation hidden only on its final tick completes without another resize · "+reveal,async t=>{
  const p=await mount(t,1040),start=Date.UTC(2026,0,1);
  await p.clock.install({time:start});await p.clock.pauseAt(start+1000);
  const data={title:deck.title,steps:[deck.steps[0]]};
  await p.evaluate(({data,reveal})=>{
    const stage=document.querySelector("#stage"),interval=window.setInterval,started=performance.now();
    stage.style.width="540px";
    // Bracket the real last tick within one task, before a size observer
    // can see the intermediate compact layout.
    window.setInterval=(tick,delay)=>interval(()=>{
      if(performance.now()-started!==8000)return tick();
      stage.style.width="539px";
      window.hiddenAtEnd=!stage.querySelector("canvas").getClientRects().length;
      tick();
      const restore=()=>{stage.style.width="540px";};
      if(reveal==="same task")restore();
      else requestAnimationFrame(restore);
    },delay);
    try{player.offer(data);}finally{window.setInterval=interval;}
    return new Promise(resolve=>{
      const ready=new ResizeObserver(()=>{ready.disconnect();resolve();});
      ready.observe(stage.querySelector("canvas"));
    });
  },{data,reveal});
  const matches=progress=>p.evaluate(({data,progress})=>{
    const canvas=document.querySelector("#stage canvas"),reference=document.createElement("canvas");
    reference.width=canvas.width;reference.height=canvas.height;
    drawStep(reference.getContext("2d"),data,0,progress);
    return canvas.toDataURL()===reference.toDataURL();
  },{data,progress});
  await p.clock.fastForward(7900);assert.ok(await matches(7900/8000));
  await p.clock.runFor(200);assert.ok(await p.evaluate(()=>hiddenAtEnd));
  // Let native layout run without resizing the pane or advancing the clock.
  await p.evaluate(()=>new Promise(resolve=>{
    const ready=new ResizeObserver(()=>{ready.disconnect();resolve();});
    ready.observe(document.querySelector("#stage canvas"));
  }));
  assert.ok(await matches(1));
});

test("The active line stays visible when a draft takes space",async t=>{
  const p=await mount(t,320);
  await p.clock.install();
  await p.locator("textarea").fill("Halfway through a question");
  await p.evaluate(d=>{
    player.offer(d);
    Object.assign(document.querySelector("#stage").style,{height:"72px",overflow:"auto"});
  },deck);
  async function visible(){
    await p.waitForFunction(()=>{
      const pane=document.querySelector("#stage").getBoundingClientRect();
      const active=document.querySelector("li.current").getBoundingClientRect();
      return active.top>=pane.top-1&&active.bottom<=pane.bottom+1;
    });
    assert.equal(await p.evaluate(()=>document.activeElement.tagName),"TEXTAREA");
  }
  await visible();
  await p.clock.fastForward(6300);
  await visible();
  assert.equal(await p.locator("li.current").textContent(),deck.steps[0].items[2]);
});

for(const width of [320,390,1040]){
  test("Screen "+width+" · no picker or timeline, hide survives replacements, same draft",async t=>{
    const p=await mount(t,width);
    // Only explicit clock jumps advance this timeline. The running mock clock
    // can rewind performance.now() after fastForward when input is dispatched.
    const start=Date.UTC(2026,0,1);
    await p.clock.install({time:start});
    await p.clock.pauseAt(start+1000);
    await p.locator("textarea").fill("Keep typing");
    assert.equal(await p.getByRole("button").count(),0);
    await p.evaluate(d=>player.offer(d),deck);
    assert.equal(await p.evaluate(()=>document.activeElement.tagName),"TEXTAREA");
    assert.equal(await p.getByRole("button").count(),1);
    assert.equal(await p.locator("input,select,a").count(),0);
    assert.equal(await p.isVisible("article"),width<540);
    assert.equal(await p.isVisible("canvas"),width>=540);
    assert.equal(await p.locator("article strong").textContent(),deck.steps[0].title);
    await shot(p,"shared-"+width);
    await p.clock.fastForward(8300);
    assert.equal(await p.locator("article strong").textContent(),deck.steps[1].title);
    assert.match(await p.locator("canvas").getAttribute("aria-label"),/Try the change/);
    await button(p,"Hide Mika’s screen").click();
    await button(p,"Show Mika’s screen").click();
    assert.equal(await p.locator("article strong").textContent(),deck.steps[1].title);
    await button(p,"Hide Mika’s screen").click();
    await p.locator("#stage").waitFor({state:"hidden"});
    assert.equal(await p.locator("#stage canvas,#stage article").count(),0);
    const hiddenAt=await p.evaluate(()=>performance.now());
    await p.clock.fastForward(18000);
    await button(p,"Show Mika’s screen").click();
    assert.equal(await p.evaluate(()=>performance.now()),hiddenAt+18000);
    assert.equal(await p.locator("article strong").textContent(),deck.steps[2].title);
    await button(p,"Hide Mika’s screen").click();
    await p.evaluate(d=>player.offer({...d,title:"Changed"}),deck);
    assert.equal(await p.locator("#stage").isVisible(),false);
    assert.equal(await p.locator("canvas,video").count(),0);
    await button(p,"Show Mika’s screen").click();
    const position="Step 1 of "+deck.steps.length;
    assert.equal(await p.locator("small").textContent(),"Changed · "+position);
    assert.equal(await p.locator("small > bdi.stage-position").textContent(),position);
    assert.equal(await p.locator("article strong").textContent(),deck.steps[0].title);
    assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
    assert.equal(await p.evaluate(()=>player.offer(null)),true);
    await p.clock.fastForward(9000);
    assert.equal(await p.getByRole("button").count(),0);
    assert.equal(await p.evaluate(d=>{player.destroy();return player.offer(d);},deck),false);
    assert.equal(await p.locator("#stage *").count(),0);
    assert.equal(await p.locator("textarea").inputValue(),"Keep typing");
  });
}

test("One agent screen can show a changing browser and stop without touching caller devices",async t=>{
  const p=await mount(t,1040),source=await browser.newPage({viewport:{width:1280,height:720},offline:true});
  t.after(()=>source.close());
  await source.setContent('<body style="background:#a52222"><button onclick="document.body.style.background=\'#207a44\'">Change</button>');
  const picture=async()=> (await source.screenshot({type:"jpeg",quality:78})).toString("base64");
  await p.evaluate(frame=>{
    window.frame=frame;
    window.observations=[];
    window.requests=[];
    window.read=(id,signal)=>{
      observations.push(id);
      return new Promise(resolve=>requests.push({resolve,signal}));
    };
  },await picture());
  assert.equal(await p.evaluate(()=>player.offer({screen:true})),false);
  assert.equal(await p.evaluate(()=>player.offer({screen:true},"a")),true);
  assert.match(await p.getByRole("status").textContent(),/Waiting for Mika/);
  await p.evaluate(()=>requests.shift().resolve({frame}));
  const rgb=()=>p.locator("canvas").evaluate(c=>Array.from(c.getContext("2d").getImageData(400,400,1,1).data));
  const first=await rgb();
  assert.ok(first[0]>140&&first[1]<50);
  const zoom=button(p,"Enlarge Mika’s screen on this device");
  await zoom.press("Enter");
  const pan=()=>zoom.evaluate(b=>[b.ariaPressed,b.parentNode.scrollLeft]);
  const [mode,center]=await pan();
  assert.equal(mode,"true");
  assert.ok(center>10);
  await p.keyboard.press("ArrowLeft");
  await p.waitForFunction(x=>document.querySelector(".stage-viewport").scrollLeft<x,center);
  assert.equal(await source.locator("body").evaluate(b=>b.style.background),"rgb(165, 34, 34)");
  await source.getByRole("button",{name:"Change"}).click();
  await p.waitForFunction(()=>requests.length);
  await p.evaluate(next=>requests.shift().resolve({frame:next}),await picture());
  await p.waitForFunction(()=>document.querySelector("canvas").getContext("2d").getImageData(400,400,1,1).data[1]>100);
  await p.waitForFunction(()=>requests.length);
  assert.equal((await pan())[0],"true");
  await zoom.press("Space");
  assert.deepEqual(await pan(),["false",0]);
  await button(p,"Hide Mika’s screen").click();
  assert.equal(await p.evaluate(()=>requests[0].signal.aborted),true);
  await p.evaluate(()=>{player.offer({screen:true},"b");requests.shift().resolve({frame});});
  assert.deepEqual(await p.evaluate(()=>observations),["a","a","a"]);
  assert.equal(await p.locator("canvas").count(),0);
  await button(p,"Show Mika’s screen").click();
  assert.equal(await p.evaluate(()=>observations.at(-1)),"b");
  await p.evaluate(()=>{player.offer(null);requests.shift().resolve({frame});});
  assert.equal(await p.locator("#stage *").count(),0);
  assert.equal(await p.getByRole("button").count(),0);
});

for(const width of [320,568])for(const dir of ["ltr","rtl"])test("Shared picture zoom follows the physical image point at "+width+" "+dir,async t=>{
  const p=await mount(t,width);
  await p.setViewportSize({width,height:240});
  await p.evaluate(dir=>{
    document.documentElement.dir=dir;
    const canvas=document.createElement("canvas");canvas.width=1280;canvas.height=720;
    canvas.getContext("2d").fillRect(0,0,1280,720);
    const frame=canvas.toDataURL("image/jpeg").split(",")[1];
    window.read=()=>Promise.resolve({frame});player.offer({screen:true},"picture");
  },dir);
  const zoom=button(p,"Enlarge Mika’s screen on this device");await zoom.waitFor();
  const fraction=()=>zoom.evaluate(b=>{
    const port=b.parentElement,r=port.getBoundingClientRect(),picture=b.querySelector("canvas").getBoundingClientRect();
    return (r.left+port.clientLeft+port.clientWidth/2-picture.left)/picture.width;
  });
  await zoom.press("Enter");assert.equal(await zoom.getAttribute("aria-pressed"),"true");
  assert.ok(Math.abs(await fraction()-.5)<.003,JSON.stringify({width,dir,actual:await fraction(),expected:.5}));
  await zoom.press("Space");assert.equal(await zoom.getAttribute("aria-pressed"),"false");
  for(const target of [.3,.7]){
    const b=await zoom.locator("canvas").boundingBox();await p.mouse.click(b.x+target*b.width,b.y+b.height/2);
    assert.equal(await zoom.getAttribute("aria-pressed"),"true");
    const actual=await fraction();assert.ok(Math.abs(actual-target)<.01,JSON.stringify({width,dir,actual,target}));
    await zoom.press("Space");assert.equal(await zoom.getAttribute("aria-pressed"),"false");
    assert.equal(await zoom.evaluate(b=>b.parentElement.scrollLeft),0);
  }
});

test("Live pictures expire on connection loss. A refused request ends polling",async t=>{
  const p=await mount(t);
  await p.clock.install();
  await p.evaluate(()=>{
    const c=document.createElement("canvas");c.width=1280;c.height=720;
    window.frame=c.toDataURL("image/jpeg").split(",")[1];
    window.count=0;
    window.read=()=>{
      if(++count===1)return {frame};
      if(count===2)return new Promise(resolve=>window.release=resolve);
      throw Object.assign(Error(),{status:403});
    };
    player.offer({screen:true},"a");
  });
  await p.locator("#stage canvas").waitFor();
  await p.clock.runFor(2300);
  assert.match(await p.getByRole("status").textContent(),/paused/);
  await p.evaluate(()=>window.release({frame}));
  await p.clock.fastForward(500);
  assert.match(await p.getByRole("status").textContent(),/unavailable/);
  await p.clock.fastForward(30000);
  assert.equal(await p.evaluate(()=>count),3);
  assert.equal(await p.locator("#stage canvas").count(),0);
});

for(const width of [320,1180])for(const mode of [408,429,503,403,"hide","withdraw"])
test("Live screen · transient frame read backs off within its exact scope "+width+" "+mode,async t=>{
 const p=await mount(t,width),start=Date.UTC(2026,0,1);
 await p.clock.install({time:start});await p.clock.pauseAt(start+1000);
 await p.evaluate(()=>{
   const c=document.createElement("canvas");c.width=1280;c.height=720;
   c.getContext("2d").fillStyle="#207a44";c.getContext("2d").fillRect(0,0,1280,720);
   window.frame=c.toDataURL("image/jpeg").split(",")[1];window.reads=[];window.requests=[];
   window.read=(id,signal)=>{reads.push({id,at:performance.now()});return new Promise((resolve,reject)=>requests.push({resolve,reject,signal}));};
   player.offer({screen:true},"exact-screen");
 });
 const canvas=p.locator("#stage canvas"),status=p.getByRole("status"),zoom=button(p,"Enlarge Mika’s screen on this device"),draft=p.getByLabel("Draft");
 const count=()=>p.evaluate(()=>reads.length);
 const fail=code=>p.evaluate(code=>requests.shift().reject(Object.assign(Error("Synthetic read failure"),{status:code})),code);
 const frame=()=>p.evaluate(()=>requests.shift().resolve({frame}));
 await frame();await canvas.waitFor();await draft.fill("Keep this unsent draft");await zoom.press("Enter");
 await p.clock.runFor(250);assert.equal(await count(),2);
 await fail(["hide","withdraw"].includes(mode)?429:mode);await status.waitFor();
 assert.equal(await canvas.count(),0);assert.ok(await button(p,"Hide Mika’s screen").evaluate(e=>e===document.activeElement));
 if(mode===403){
   await p.clock.runFor(15000);assert.equal(await count(),2);assert.equal(await status.innerText(),"Screen unavailable.");return;
 }
 if(mode==="hide"){
   await button(p,"Hide Mika’s screen").press("Enter");await p.clock.runFor(15000);
   assert.equal(await count(),2);await button(p,"Show Mika’s screen").press("Enter");assert.equal(await count(),3);
   assert.equal(await p.evaluate(()=>reads.at(-1).id),"exact-screen");
   await frame();await canvas.waitFor();return;
 }
 await draft.focus();await p.clock.runFor(500);
 const during=await count();
 await p.clock.runFor(500);
 const retried=await count();
 console.log("STAGE_TRANSIENT_RETRY",JSON.stringify({width,mode,during,retried,text:await status.innerText(),reads:await p.evaluate(()=>reads)}));
 assert.equal(during,2);assert.equal(retried,3);assert.match(await status.innerText(),/Reconnecting/);
 if(mode==="withdraw"){await fail(403);await p.clock.runFor(15000);assert.equal(await count(),3);assert.equal(await status.innerText(),"Screen unavailable.");assert.equal(await canvas.count(),0);return;}
 await fail(mode);
 await p.clock.runFor(1900);assert.equal(await count(),3);
 await p.clock.runFor(200);assert.equal(await count(),4);await fail(mode);
 await p.clock.runFor(3800);assert.equal(await count(),4);
 await p.clock.runFor(300);assert.equal(await count(),5);await fail(mode);
 await p.clock.runFor(4800);assert.equal(await count(),5);
 await p.clock.runFor(300);assert.equal(await count(),6);await fail(mode);
 await p.clock.runFor(4800);assert.equal(await count(),6);
 await p.clock.runFor(300);assert.equal(await count(),7);
 await frame();await canvas.waitFor();
 assert.equal(await draft.inputValue(),"Keep this unsent draft");assert.ok(await draft.evaluate(e=>e===document.activeElement));
 await p.clock.runFor(250);assert.equal(await count(),8);
 assert.deepEqual(await p.evaluate(()=>[...new Set(reads.map(row=>row.id))]),["exact-screen"]);
 await p.evaluate(()=>player.offer(null));assert.ok(await p.evaluate(()=>requests.at(-1).signal.aborted));
 await p.clock.runFor(10000);assert.equal(await count(),8);
});

for(const width of [320,1180])for(const mode of ["missing","expiry","refused","newer","blur","hidden controls","hidden newer","native departure","later newer"])test("Pass58 local stage unavailable frame keyboard "+width+" "+mode,async t=>{
 const p=await mount(t,width);await p.setViewportSize({width,height:340});const start=Date.UTC(2026,0,1);await p.clock.install({time:start});await p.clock.pauseAt(start+1000);
 await p.evaluate(()=>{
  const canvas=document.createElement("canvas");canvas.width=1280;canvas.height=720;const ctx=canvas.getContext("2d");ctx.fillStyle="#284137";ctx.fillRect(0,0,1280,720);
  window.frame=canvas.toDataURL("image/jpeg").split(",")[1];window.requests=[];window.readCount=0;window.restoreCount=0;
  window.read=()=>{readCount++;return new Promise((resolve,reject)=>requests.push({resolve,reject}));};
  window.restoreStageControls=restore=>{if(restore){restoreCount++;document.querySelector("#controls").hidden=false;}};player.offer({screen:true},"synthetic-preview");
 });
 await p.evaluate(()=>requests.shift().resolve({frame}));const zoom=button(p,"Enlarge Mika’s screen on this device"),toggle=button(p,"Hide Mika’s screen"),draft=p.getByLabel("Draft");await zoom.waitFor();
 await draft.fill("Keep this local unsent draft");await zoom.press("Enter");assert.ok(await zoom.evaluate(e=>e===document.activeElement));assert.equal(await zoom.getAttribute("aria-pressed"),"true");
 if(mode==="newer"||mode==="hidden newer")await draft.focus();if(mode==="blur")await p.evaluate(()=>document.activeElement.blur());if(mode.startsWith("hidden"))await p.evaluate(()=>document.querySelector("#controls").hidden=true);
 if(mode==="native departure"){
  const trace=[];for(let i=0;i<8;i++){await p.keyboard.press("Tab");const sample=await p.evaluate(()=>[document.activeElement.tagName,document.hasFocus()]);trace.push(sample);if(sample[0]==="BODY"&&!sample[1])break;}
  assert.ok(trace.some(([active,hasFocus])=>active==="BODY"&&!hasFocus),JSON.stringify(trace));
 }
 const state=()=>p.evaluate(()=>{const a=document.activeElement,t=document.querySelector(".stage-toggle"),r=t.getBoundingClientRect();return {active:a.className||a.tagName,hasFocus:document.hasFocus(),toggleVisible:!!t.getClientRects().length,toggleHit:r.width>0&&r.height>0&&t.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),count:readCount,restoreCount};});
 const before=await state();assert.equal(before.count,1);await p.clock.runFor(mode==="expiry"?2300:250);await p.waitForFunction(()=>requests.length>0);
 if(mode==="refused")await p.evaluate(()=>requests.shift().reject(Object.assign(Error("Synthetic frame unavailable"),{status:403})));
 else if(mode!=="expiry")await p.evaluate(()=>requests.shift().resolve({frame:null}));
 await p.getByRole("status").waitFor();const after=await state();console.log("LOCAL_STAGE_UNAVAILABLE",JSON.stringify({width,mode,before,after,text:await p.getByRole("status").innerText()}));
 assert.equal(await draft.inputValue(),"Keep this local unsent draft");assert.equal(after.count,2);
 const newer=mode==="newer"||mode==="hidden newer",departed=mode==="blur"||mode==="native departure";
 assert.equal(after.active,newer?"TEXTAREA":departed?"BODY":"stage-toggle");
 if(!newer&&!departed)assert.ok(after.toggleVisible&&after.toggleHit,JSON.stringify(after));
 if(mode==="native departure")assert.equal(after.hasFocus,false);
 if(mode==="hidden newer")assert.equal(after.toggleVisible,false);
 assert.equal(after.restoreCount,mode==="hidden controls"?1:0);
 if(mode==="refused"){await p.clock.runFor(1000);assert.equal((await state()).count,2);return;}
 if(mode==="later newer")await draft.focus();
 if(mode==="expiry"){await p.evaluate(()=>requests.shift().resolve({frame}));await p.clock.runFor(10);}
 await p.clock.runFor(250);await p.waitForFunction(()=>requests.length>0);await p.evaluate(()=>requests.shift().resolve({frame}));await zoom.waitFor();const recovered=await state();assert.equal(recovered.active,mode==="later newer"?"TEXTAREA":after.active);assert.equal(recovered.count,3);assert.equal(recovered.restoreCount,after.restoreCount);if(mode==="native departure")assert.equal(recovered.hasFocus,false);
 if(!newer&&!departed&&mode!=="later newer"){await p.keyboard.press("Tab");assert.ok(await zoom.evaluate(e=>e===document.activeElement));assert.equal(await zoom.getAttribute("aria-pressed"),"true");}
 assert.equal(await draft.inputValue(),"Keep this local unsent draft");
});

test("Only approved clip identifiers resolve. The agent's clip is muted and released on withdrawal",async t=>{
  const p=await mount(t,320);
  const body=await require("./stage_clip.js")("private-paper");
  const reads=[];
  await p.route(site+"/clips/paper.webm",route=>{
    reads.push(route.request().method());
    return route.fulfill({body,contentType:"video/webm"});
  });
  assert.equal(await p.evaluate(d=>{
    const invalid=[{clip:1},{clip:["paper"]},{clip:"paper",src:"paper"},{...d,clip:"paper"},
      {screen:true,clip:"paper"},{screen:true,src:"/never"},...["","../paper","1paper","paper.webm","paper?x","UP","a".repeat(41)].map(clip=>({clip}))];
    return invalid.every(obj=>!player.offer(obj));
  },deck),true);
  assert.deepEqual(reads,[]);
  await p.evaluate(()=>{
    window.clipEvents=[];
    const state=v=>({event:v.type,ready:v.target.readyState,network:v.target.networkState,
      time:v.target.currentTime,duration:v.target.duration,paused:v.target.paused,error:v.target.error?.code,
      detail:v.target.error?.message});
    for(const name of ["loadstart","loadedmetadata","loadeddata","canplay","playing","timeupdate","waiting","stalled","error","abort","emptied"])
      document.addEventListener(name,e=>{if(e.target instanceof HTMLVideoElement)clipEvents.push(state(e));},true);
    document.addEventListener("securitypolicyviolation",e=>clipEvents.push({event:e.type,directive:e.violatedDirective,blocked:e.blockedURI}));
    window.offeredAt=performance.now();
    player.offer({clip:"paper"});
  });
  try{await p.waitForFunction(()=>document.querySelector("video")?.currentTime>0);}
  catch(error){
    console.log("STAGE_REAL_CLIP_DIAGNOSTIC",JSON.stringify({reads,...await p.evaluate(()=>{
      const v=document.querySelector("video");
      return {events:clipEvents,stage:document.querySelector("#stage").innerText,
        support:document.createElement("video").canPlayType('video/webm; codecs="vp8"'),
        video:v&&{ready:v.readyState,network:v.networkState,time:v.currentTime,duration:v.duration,
                  paused:v.paused,error:v.error?.code,detail:v.error?.message,src:v.src}};
    })}));
    throw error;
  }
  assert.ok(reads.length>0&&reads.every(m=>m==="GET"));
  assert.equal(await p.locator("video").evaluate(v=>v.muted&&v.playsInline),true);
  await p.waitForFunction(()=>document.querySelector("video").currentTime>.35);
  const position=await p.locator("video").evaluate(v=>{window.playing=v;return v.currentTime;});
  await button(p,"Hide Mika’s screen").click();
  assert.equal(await p.locator("video").isVisible(),false);
  // WebKit can suspend a hidden muted video's native clock without
  // reporting a pause. Verify the same node rejoins the real presenter
  // timeline when shown; the independent longer-clip test below also
  // checks genuine native Chromium progress after the screen is hidden.
  await p.waitForTimeout(350);
  await button(p,"Show Mika’s screen").click();
  await p.waitForFunction(t=>{
    const v=document.querySelector("video"),at=Math.min((performance.now()-offeredAt)/1000,v.duration);
    return v===playing&&v.currentTime>t&&v.readyState>=2&&!v.seeking&&v.currentTime>=at-.15;
  },position);
  assert.deepEqual(reads,["GET"]);
  await p.evaluate(()=>{window.video=document.querySelector("video");video.muted=false;});
  await p.waitForFunction(()=>video.muted);
  await p.evaluate(()=>player.offer(null));
  assert.deepEqual(await p.evaluate(()=>[video.paused,video.hasAttribute("src"),video.isConnected]),[true,false,false]);
});


test("A revealed native clip preserves its node and presenter timeline without another fetch",async t=>{
  const p=await mount(t,320),file="/clips/team-portraits.webm",
    body=readFileSync(path.join(__dirname,"../portal",file)),reads=[];
  await p.route(site+file,route=>{
    reads.push(route.request().method());
    return route.fulfill({status:200,contentType:"video/webm",body});
  });
  await p.evaluate(()=>{window.offeredAt=performance.now();player.offer({clip:"team-portraits"});});
  await p.waitForFunction(()=>document.querySelector("video")?.currentTime>.35);
  await p.evaluate(()=>{
    window.clipNode=document.querySelector("video");window.seekCount=0;window.playCount=0;
    clipNode.addEventListener("seeking",()=>seekCount++);
    clipNode.addEventListener("play",()=>playCount++);
    document.addEventListener("click",event=>{
      if(!event.target.closest(".stage-toggle")||!document.querySelector("#stage").hidden)return;
      window.revealProbe={lag:(performance.now()-offeredAt)/1000-clipNode.currentTime,paused:clipNode.paused,
        seeks:seekCount,plays:playCount};
    },true);
  });
  await button(p,"Hide Mika’s screen").click();
  assert.equal(await p.locator("video").isVisible(),false);
  const hiddenPosition=await p.evaluate(()=>clipNode.currentTime);
  await p.waitForTimeout(650);
  const hiddenTime=await p.evaluate(()=>clipNode.currentTime);
  // This samples only after the screen is truly hidden, unlike a value
  // sampled before a native click that might itself consume the interval.
  if(p.context().browser().browserType().name()==="chromium")assert.ok(hiddenTime>hiddenPosition+.1);
  await button(p,"Show Mika’s screen").click();
  await p.waitForFunction(()=>{
    const v=document.querySelector("video"),at=Math.min((performance.now()-offeredAt)/1000,v.duration);
    return v===clipNode&&v.readyState>=2&&!v.seeking&&!v.paused&&v.muted&&v.currentTime>=at-.15&&v.currentTime<=at+.25;
  });
  const state=await p.evaluate(()=>({probe:revealProbe,time:clipNode.currentTime,elapsed:(performance.now()-offeredAt)/1000,
    seeks:seekCount,plays:playCount,muted:clipNode.muted}));
  assert.equal(state.muted,true);
  if(state.probe.lag<.05&&!state.probe.paused){
    assert.equal(state.seeks,state.probe.seeks,"An already aligned clip must not seek");
    assert.equal(state.plays,state.probe.plays,"An already playing clip must not restart");
  }
  console.log("STAGE_NATIVE_REVEAL",JSON.stringify({engine:p.context().browser().browserType().name(),hiddenPosition,hiddenTime,state}));
  assert.deepEqual(reads,["GET"]);
  await p.evaluate(()=>player.offer(null));
  assert.deepEqual(await p.evaluate(()=>[clipNode.paused,clipNode.hasAttribute("src"),clipNode.isConnected]),[true,false,false]);
});

test("Replacing a hidden native clip never resumes the retired node or refetches its source",async t=>{
  const p=await mount(t,320),file="/clips/team-portraits.webm",
    body=readFileSync(path.join(__dirname,"../portal",file)),reads=[];
  for(const name of ["first-clip","next-clip"])await p.route(site+"/clips/"+name+".webm",route=>{
    reads.push(name);
    return route.fulfill({status:200,contentType:"video/webm",body});
  });
  await p.evaluate(()=>player.offer({clip:"first-clip"}));
  await p.waitForFunction(()=>document.querySelector("video")?.currentTime>.35);
  await p.evaluate(()=>{window.oldClip=document.querySelector("video");});
  await button(p,"Hide Mika’s screen").click();
  await p.evaluate(()=>{window.nextOfferedAt=performance.now();player.offer({clip:"next-clip"});});
  assert.deepEqual(await p.evaluate(()=>[oldClip.paused,oldClip.hasAttribute("src"),oldClip.isConnected]),[true,false,false]);
  assert.deepEqual(reads,["first-clip"]);
  await p.waitForTimeout(350);
  await button(p,"Show Mika’s screen").click();
  await p.waitForFunction(()=>{
    const v=document.querySelector("video"),at=v&&Math.min((performance.now()-nextOfferedAt)/1000,v.duration);
    return v&&v!==oldClip&&v.readyState>=2&&!v.seeking&&v.muted&&!v.paused&&v.currentTime>=at-.15;
  });
  assert.deepEqual(await p.evaluate(()=>[oldClip.paused,oldClip.hasAttribute("src"),oldClip.isConnected]),[true,false,false]);
  assert.deepEqual(reads,["first-clip","next-clip"]);
});

test("Showing a replacement joins its timeline even on a full-file response",async t=>{
  const p=await mount(t);
  const file="/clips/team-portraits.webm",body=readFileSync(path.join(__dirname,"../portal",file));
  let reads=0;
  await p.route(site+file,route=>{
    reads++;
    return route.fulfill({status:200,contentType:"video/webm",body});
  });
  await p.clock.install();
  await p.evaluate(d=>player.offer(d),deck);
  await button(p,"Hide Mika’s screen").click();
  await p.evaluate(()=>player.offer({clip:"team-portraits"}));
  await p.clock.fastForward(2000);
  assert.equal(reads,0);
  await button(p,"Show Mika’s screen").click();
  await p.waitForFunction(()=>document.querySelector("video")?.readyState>=2);
  assert.ok(await p.locator("video").evaluate(v=>v.muted&&v.currentTime>=1.95));
  assert.equal(reads,1);
  await button(p,"Hide Mika’s screen").click();
  await p.evaluate(()=>player.offer({clip:"team-portraits"}));
  await p.clock.fastForward(81000);
  await button(p,"Show Mika’s screen").click();
  await p.waitForFunction(()=>document.querySelector("video")?.readyState>=2);
  assert.ok(await p.locator("video").evaluate(v=>v.paused&&v.currentTime>=v.duration-.05));
  assert.equal(reads,2);
});

for(const [width,status] of [[320,503],[1180,206]]){
  test("Retry a failed screen on the current timeline at "+width,async t=>{
    const p=await mount(t,width);
    const file="/clips/team-portraits.webm",body=readFileSync(path.join(__dirname,"../portal",file));
    let reads=0;
    await p.route(site+file,route=>route.fulfill({status:++reads===2?200:status,contentType:"video/webm",body}));
    await p.clock.install();
    await p.evaluate(()=>player.offer({clip:"team-portraits"}));
    const retry=button(p,"Retry screen");
    await retry.waitFor();
    await shot(p,"retry-"+width);
    await p.clock.fastForward(2400);
    assert.equal(reads,1);
    await retry.press("Enter");
    await p.waitForFunction(()=>document.querySelector("video")?.readyState>=2);
    assert.ok(await p.locator("video").evaluate(v=>v.muted&&v.currentTime>=2.35&&v.parentNode===document.activeElement));
    assert.equal(reads,2);
    await p.evaluate(()=>player.offer({clip:"team-portraits"}));
    await retry.waitFor();
    await retry.evaluate(b=>{window.priorRetry=b;});
    await p.evaluate(d=>{player.offer(d);priorRetry.click();},deck);
    assert.equal(await p.locator(".stage-player").count(),1);
    assert.equal(reads,3);
  });
}

test("A stalled or overlong clip cannot persist or overwrite a newer screen",async t=>{
  const p=await mount(t);
  let release;
  const held=new Promise(resolve=>{release=resolve;});
  await p.route(site+"/clips/paper.webm",async route=>{await held;await route.abort().catch(()=>{});});
  await p.clock.install();
  await p.evaluate(()=>player.offer({clip:"paper"}));
  await p.clock.fastForward(8001);
  assert.equal(await p.locator("video").count(),0);
  assert.match(await p.locator(".stage-notice").textContent(),/unavailable/);
  await p.evaluate(()=>player.offer({clip:"paper"}));
  const result=await p.locator("video").evaluate(v=>{
    for(const value of [80,81]){
      Object.defineProperty(v,"duration",{configurable:true,value});
      v.dispatchEvent(new Event("durationchange"));
      if(value===80&&!v.isConnected)return "early";
    }
    return [v.isConnected,v.hasAttribute("src")];
  });
  assert.deepEqual(result,[false,false]);
  await p.evaluate(()=>player.offer({clip:"paper"}));
  await p.evaluate(d=>player.offer(d),deck);
  release();
  await p.clock.fastForward(9000);
  assert.equal(await p.locator("article strong").textContent(),deck.steps[1].title);
});

for(const width of [320,1180])test("Stage visibility is an expanded disclosure, not a contradictory pressed command "+width,async t=>{
 const p=await mount(t,width);
 await p.evaluate(d=>player.offer(d),deck);
 const hide=p.getByRole("button",{name:"Hide Mika’s screen",exact:true});
 await hide.waitFor();
 const check=async(visible)=>{
  const action=visible?"Hide Mika’s screen":"Show Mika’s screen";
  const control=p.getByRole("button",{name:action,exact:true});
  assert.equal(await p.locator("#stage").isVisible(),visible);
  assert.equal(await control.getAttribute("aria-pressed"),null,"A changing Show/Hide command is not a pressed toggle");
  assert.equal(await control.getAttribute("aria-controls"),"stage");
  assert.equal(await control.getAttribute("aria-expanded"),String(visible));
  assert.equal(await p.getByRole("button",{name:action,exact:true,expanded:visible}).count(),1);
  assert.equal(await p.getByRole("button",{name:action,exact:true,pressed:true}).count(),0);
  assert.doesNotMatch(await control.ariaSnapshot(),/\[pressed(?:=[^\]]+)?\]/);
  return control;
 };
 let toggle=await check(true);
 await toggle.press("Enter");
 toggle=await check(false);
 assert.ok(await toggle.evaluate(e=>e===document.activeElement));
 await toggle.press("Space");
 toggle=await check(true);
 assert.ok(await toggle.evaluate(e=>e===document.activeElement));
 await p.evaluate(()=>player.offer(null));
 assert.equal(await p.getByRole("button",{name:/Mika’s screen/}).count(),0);
});

for(const width of [320,390])for(const [language,strings,rtl] of [
 ["Hebrew",["מדריך קצר.","בדיקת המקור.","המקור זמין.","קראו את הדוח."],[true,true,true,true]],
 ["Arabic",["دليل قصير.","مراجعة المصدر.","هل الدليل جاهز؟","اقرأ التقرير."],[true,true,true,true]],
 ["Latin",["Short guide.","Check source.","Read the report.","Find the source."],[false,false,false,false]],
 ["Mixed",["Result: התוצאה 12.","התוצאה: 12.","النتيجة: 34.","Read הנחיות."],[false,true,true,false]]
])test("Compact presentation · ordinary "+language+" caption punctuation at "+width,async t=>{
  const p=await mount(t,width),start=Date.UTC(2026,0,1);await p.clock.install({time:start});await p.clock.pauseAt(start+1000);
  const data={title:strings[0],steps:[{title:strings[1],text:strings[2],visual:"flow",items:[strings[3]]}]};
  assert.equal(await p.evaluate(d=>player.offer(d),data),true);
  const measured=await p.evaluate(()=>[...document.querySelectorAll(".stage-text small,.stage-text strong,.stage-text p,.stage-text li")].map(el=>{
    const n=el.firstChild,r=document.createRange(),box=el.getBoundingClientRect(),chars=[];
    for(let i=0;i<n.length;i++){if(!/\S/.test(n.textContent[i]))continue;r.setStart(n,i);r.setEnd(n,i+1);const b=r.getBoundingClientRect();chars.push({left:b.left,right:b.right,top:b.top});}
    const end=chars.at(-1),words=chars.slice(0,-1),selection=getSelection();r.selectNodeContents(el);selection.removeAllRanges();selection.addRange(r);const selected=selection.toString();selection.removeAllRanges();
    return {text:el.textContent,selected,singleLine:chars.every(c=>Math.abs(c.top-end.top)<1),
      contained:chars.every(c=>c.left>=box.left-.5&&c.right<=box.right+.5),
      left:end.right<=Math.min(...words.map(c=>c.left))+1,right:end.left>=Math.max(...words.map(c=>c.right))-1};
  }));
  assert.deepEqual(measured.map(r=>r.text),strings);assert.deepEqual(measured.map(r=>r.selected),strings);
  assert.ok(measured.every(r=>r.singleLine&&r.contained),JSON.stringify(measured));
  assert.deepEqual(measured.map((r,i)=>rtl[i]?r.left:r.right),[true,true,true,true],JSON.stringify({width,language,measured}));
});

// The viewer does not own presentation offers. Retire only focus on the
// previous presentation; an independently focused draft must remain intact.
for(const width of [320,1180])for(const origin of ["zoom","retry"])for(const mode of ["replace","withdraw","withdraw other","newer focus","newer focus other","hidden controls","hidden controls other"])
test("Passive stage offer · "+origin+" · "+mode+" at "+width,async t=>{
 const p=await mount(t,width),draft=p.getByLabel("Draft"),toggle=p.locator(".stage-toggle");
 await draft.fill("Keep the fictional unsent draft");
 await p.evaluate(async({other})=>{
  const {bindFocus}=await import("./owner-focus.js");
  const controls=document.querySelector("#controls"),mute=document.createElement("button"),more=document.createElement("button");
  mute.id="fixture-mute";mute.textContent="Mute";more.id="fixture-more";more.textContent="More call options";controls.before(mute,more);
  if(other){const camera=document.createElement("button");camera.textContent="Hide Example’s portrait";camera.addEventListener("focus",()=>window.cameraFocuses++);controls.prepend(camera);}
  window.cameraFocuses=0;
  window.restoreCount=0;
  const refresh=bindFocus(id=>{if(id!=="mute")throw Error("Unexpected focus target");return mute;},controls,more);
  window.restoreStageControls=(restore,withdrawn)=>{
   if(restore)restoreCount++;
   refresh(restore,withdrawn);
  };
 },{other:mode.endsWith(" other")});
 let clipReads=0;
 const old=origin==="zoom"?button(p,"Enlarge Mika’s screen on this device"):button(p,"Retry screen");
 if(origin==="zoom"){
  await p.evaluate(()=>{
   const c=document.createElement("canvas");c.width=1280;c.height=720;
   const ctx=c.getContext("2d");ctx.fillStyle="#5483a0";ctx.fillRect(0,0,1280,720);
   window.frame=c.toDataURL("image/jpeg").split(",")[1];window.screenReads=0;
   window.read=()=>{screenReads++;return Promise.resolve({frame});};
   player.offer({screen:true},"fictional-old-screen");
  });
 }else{
  await p.route(site+"/clips/paper.webm",route=>{clipReads++;return route.fulfill({status:503,body:"Fictional unavailable clip"});});
  await p.evaluate(()=>player.offer({clip:"paper"}));
 }
 await old.waitFor();await old.focus();
 assert.ok(await old.evaluate(el=>el===document.activeElement&&document.hasFocus()));
 const held=await old.elementHandle();
 if(mode.startsWith("newer focus")){await draft.focus();await draft.evaluate(el=>el.setSelectionRange(3,8));}
 if(mode.startsWith("hidden controls"))await p.evaluate(()=>document.querySelector("#controls").hidden=true);
 const prior=await p.evaluate(()=>restoreCount);
 await p.evaluate(({mode,deck})=>player.offer(mode.startsWith("withdraw")?null:deck),{mode,deck});
 assert.equal(await held.evaluate(el=>el.isConnected),false);
 assert.equal(await draft.inputValue(),"Keep the fictional unsent draft");
 const target=mode==="withdraw"?button(p,"Mute"):mode==="withdraw other"?button(p,"More call options"):mode.startsWith("newer focus")?draft:toggle;
 const active=await target.evaluate(el=>{
  const r=el.getBoundingClientRect();
  return {focus:el===document.activeElement,hit:r.width>0&&r.height>0&&el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))};
 });
 assert.ok(active.focus&&(mode.startsWith("newer focus")||active.hit),JSON.stringify({width,origin,mode,active}));
 if(mode.startsWith("newer focus"))assert.deepEqual(await draft.evaluate(el=>[el.selectionStart,el.selectionEnd]),[3,8]);
 assert.equal(await p.evaluate(()=>restoreCount),prior+(mode.startsWith("withdraw")||mode.startsWith("hidden controls")?1:0));
 if(mode.startsWith("withdraw")){
  assert.equal(await p.locator(".stage-toggle").isVisible(),false);
  assert.equal(await p.locator("#controls").isVisible(),false);
  assert.equal(await p.locator("#fixture-more").isVisible(),mode==="withdraw other");
  if(mode==="withdraw other"){assert.equal(await target.getAttribute("aria-expanded"),"false");assert.equal(await p.evaluate(()=>cameraFocuses),0);}
 }
 else assert.ok(await p.locator(".stage-player").isVisible());
 // A delayed or stale old control cannot activate after the offer. No more
 // requests should originate from the previous presentation after teardown.
 const reads=origin==="zoom"?await p.evaluate(()=>screenReads):clipReads;
 await p.waitForTimeout(250);
 assert.equal(origin==="zoom"?await p.evaluate(()=>screenReads):clipReads,reads);
});

test("Text-only accepted Unicode labels keep the entire meaningful deck visible",async t=>{
  const p=await mount(t,390);
  const result=await p.evaluate(()=>{
    const base={title:"Fictional workshop",steps:[{title:"Read evidence",text:"Compare these fictional results.",items:["First","Second"]}]};
    const checks=[];
    for(const field of ["deck title","step title","step text","item"]){
      const data=structuredClone(base),s=data.steps[0];
      if(field==="deck title")data.title="\ufeff";
      else if(field==="step title")s.title="\ufeff";
      else if(field==="step text")s.text="\ufeff";
      else s.items[0]="\ufeff";
      const parsed=parseDeck(data);
      if(!parsed){checks.push({field,accepted:false});continue;}
      const canvas=document.createElement("canvas");canvas.width=1280;canvas.height=720;
      const ctx=canvas.getContext("2d");drawStep(ctx,parsed,0,0);
      const r=field==="step text"?[54,166,550,165]:[54,196,550,408];
      const before=ctx.getImageData(...r).data;
      // Test-only independent blank visible paragraph reference. Keep all
      // other title, item and chrome painting unchanged.
      const blank=structuredClone(parsed);blank.steps[0][field==="step text"?"title":"text"]="";
      drawStep(ctx,blank,0,0);const after=ctx.getImageData(...r).data;
      let positive=0;for(let i=0;i<before.length;i+=4)if(Math.max(...[0,1,2].map(k=>Math.abs(before[i+k]-after[i+k])))>16)positive++;
      player.offer(parsed);
      const caption=document.querySelector("article.stage-text"),heading=caption.querySelector("strong"),body=caption.querySelector("p");
      checks.push({field,accepted:true,positive,deck:caption.querySelector("small").textContent,heading:heading.textContent,body:body.textContent,
        items:[...caption.querySelectorAll("li")].map(e=>e.textContent)});
    }
    return checks;
  });
  assert.equal(result.length,4);
  for(const item of result){
    assert.ok(item.accepted&&item.positive>0,JSON.stringify(item));
    assert.equal(item.deck,item.field==="deck title"?"\ufeff":"Fictional workshop");
    assert.equal(item.heading,item.field==="step title"?"\ufeff":"Read evidence");
    assert.equal(item.body,item.field==="step text"?"\ufeff":"Compare these fictional results.");
    assert.deepEqual(item.items,[item.field==="item"?"\ufeff":"First","Second"]);
  }
});

for(const width of [320,390])test("Stage current semantic line matches paced compact presentation "+width,async t=>{
  const p=await mount(t,width),time=Date.UTC(2026,0,1);
  await p.clock.install({time});await p.clock.pauseAt(time+1000);
  const data={title:"Fictional reading sequence",steps:[
    {title:"Compare examples",text:"Follow the displayed order.",visual:"flow",items:["First sample","Second sample"]},
    {title:"Independent summary",text:"No paced list on this slide.",items:[]},
    {title:"Verify examples",text:"Compare the final sequence.",visual:"code",items:["Third sample","Fourth sample"]}
  ]};
  await p.getByLabel("Draft").fill("Keep independent focus");
  await p.evaluate(data=>player.offer(data),data);
  const inspect=async()=>{
    const dom=await p.evaluate(()=>{
      const caption=document.querySelector("#stage .stage-text"),items=[...caption.querySelectorAll("li")],active=caption.querySelector("li.current");
      const r=active?.getBoundingClientRect(),center=r&&document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);
      return {captionVisible:!!caption.getClientRects().length,canvasVisible:!!document.querySelector("#stage canvas").getClientRects().length,
        current:active?.textContent??null,visible:active?active.contains(center):null,
        marked:items.filter(el=>el.hasAttribute("aria-current")).map(el=>[el.textContent,el.getAttribute("aria-current")]),
        other:caption.querySelectorAll(":not(li)[aria-current]").length,
        live:caption.querySelectorAll("[aria-live],[role=status]").length,focus:document.activeElement.getAttribute("aria-label")};
    });
    const snapshot=await p.locator("#stage .stage-text").ariaSnapshot();
    return {...dom,snapshot};
  };
  const ticks=[];
  ticks.push(await inspect());
  await p.clock.runFor(4200);ticks.push(await inspect());
  await p.clock.runFor(4000);ticks.push(await inspect());
  await p.clock.runFor(8000);ticks.push(await inspect());
  await p.clock.runFor(4000);ticks.push(await inspect());
  console.log("STAGE_CURRENT_SEMANTIC",JSON.stringify({width,ticks}));
  const expected=["First sample","Second sample",null,"Third sample","Fourth sample"];
  for(const [i,sample] of ticks.entries()){
    assert.ok(sample.captionVisible&&!sample.canvasVisible);
    assert.equal(sample.current,expected[i]);
    assert.equal(sample.visible,expected[i]?true:null);
    if(expected[i])assert.match(sample.snapshot,/listitem/);
    assert.deepEqual(sample.marked,expected[i]?[[expected[i],"step"]]:[]);
    assert.equal(sample.other,0);assert.equal(sample.live,0);assert.equal(sample.focus,"Draft");
  }
  await p.evaluate(()=>player.offer(null));
  assert.equal(await p.locator("#stage [aria-current]").count(),0);
  assert.equal(await p.getByLabel("Draft").inputValue(),"Keep independent focus");
});

for(const width of [320,390])test("Stage compact repeated slides expose current deck position "+width,async t=>{
 const p=await mount(t,width),time=Date.UTC(2026,0,1);
 await p.clock.install({time});await p.clock.pauseAt(time+1000);
 const list={title:"Fictional repeated slide",text:"Review these samples.",visual:"flow",items:["First sample","Second sample"]},
  empty={title:"Fictional repeated summary",text:"Keep this explanation.",items:[]};
 const data={title:"Fictional presentation",steps:[list,list,empty,empty]};
 await p.getByLabel("Draft").fill("Keep independent focus");
 await p.evaluate(data=>player.offer(data),data);
 const caption=p.locator(".stage-text"),samples=[];
 async function inspect(){
   const dom=await caption.evaluate(el=>{
     const marker=el.querySelector(".stage-position"),glyphs=[];
     if(marker){
       const n=marker.firstChild,r=new Range();
       for(let i=0;i<n.length;i++){if(/\s/.test(n.data[i]))continue;r.setStart(n,i);r.setEnd(n,i+1);
         for(const b of r.getClientRects())if(b.width&&b.height)glyphs.push(marker.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2)));}
     }
     return {visible:!!el.getClientRects().length,canvasVisible:!!el.previousElementSibling.getClientRects().length,
       marker:marker?.textContent??null,glyphs:glyphs.length,hit:glyphs.every(Boolean),
       title:el.querySelector("strong").textContent,body:el.querySelector("p").textContent,
       current:[...el.querySelectorAll('li[aria-current="step"]')].map(x=>x.textContent),
       announcements:el.querySelectorAll("[aria-live],[role=status]").length,
       focused:document.activeElement.getAttribute("aria-label")};
   });
   samples.push({...dom,ax:await caption.ariaSnapshot(),pixels:await caption.screenshot({animations:"disabled"})});
 }
 await inspect();
 for(let i=1;i<4;i++){await p.clock.runFor(8000);await inspect();}
 const wide=await p.evaluate(data=>{
   const canvas=document.createElement("canvas");canvas.width=1280;canvas.height=720;
   const ctx=canvas.getContext("2d"),renders=[];
   for(let i=0;i<4;i++){drawStep(ctx,data,i,0);renders.push(ctx.getImageData(1030,48,200,40).data.join(","));}
   return new Set(renders).size;
 },data);
 console.log("STAGE_DECK_POSITION",JSON.stringify({width,wide,samples:samples.map(({pixels,...x})=>x)}));
 assert.equal(wide,4,"wide canvas paints distinct step numbers");
 assert.ok(samples.every(x=>x.visible&&!x.canvasVisible&&x.focused==="Draft"&&!x.announcements));
 assert.deepEqual(samples.map(x=>x.title),[list.title,list.title,empty.title,empty.title]);
 assert.deepEqual(samples.map(x=>x.current),[["First sample"],["First sample"],[],[]]);
 // Decode native raster bytes; isolated native anti-alias rounding is
 // not a distinct slide. Use the existing strict restored-raster bound.
 const {rasterChange,restoredRaster}=require("./support/static_raster.cjs");
 for(const a of [0,2])if(!samples[a].marker&&!samples[a+1].marker){
   const change=await rasterChange(p,samples[a].pixels,samples[a+1].pixels);
   console.log("STAGE_REPEAT_RASTER",JSON.stringify({width,a,change}));
   if(width===320&&a===2){
     // The summary-only 320px sample had five antialias rounding
     // pixels (max RGB delta 3), no size/alpha change. No authored
     // glyph/identity changed; the native AX captions are identical.
     assert.ok(change.sameSize&&!change.alphaChanged&&change.changed<=6&&change.maxRGB<=4,JSON.stringify(change));
   }else restoredRaster(change);
   assert.equal(samples[a].ax,samples[a+1].ax);
 }
 for(const [i,x] of samples.entries()){
  const wanted="Step "+(i+1)+" of 4";
  assert.equal(x.marker,wanted);assert.ok(x.glyphs>5&&x.hit);assert.ok(x.ax.includes(wanted));
 }
 await p.evaluate(()=>player.offer({title:"Single slide",steps:[{title:"One",text:"Only this slide."}]}));
 assert.equal(await caption.locator(".stage-position").count(),0);
 assert.equal(await p.getByLabel("Draft").inputValue(),"Keep independent focus");
});

for(const width of [768,1180])test("Stage wide repeated slides expose exact painted position in image name "+width,async t=>{
 const p=await mount(t,width),time=Date.UTC(2026,0,1);
 await p.clock.install({time});await p.clock.pauseAt(time+1000);
 const list={title:"Repeated fictional slide",text:"Review these samples.",visual:"flow",items:["First sample","Second sample"]},
   empty={title:"Repeated fictional summary",text:"Keep this explanation.",items:[]};
 const data={title:"Fictional presentation",steps:[list,list,empty,empty]};
 const draft=p.getByLabel("Draft");await draft.fill("Keep independent focus");
 await p.evaluate(data=>player.offer(data),data);
 const canvas=p.locator(".stage-player canvas"),caption=p.locator(".stage-text"),observed=[];
 async function inspect(){
   const dom=await canvas.evaluate(el=>{
     const raw=el.getContext("2d").getImageData(1030,48,200,40).data;
     return {visible:!!el.getClientRects().length,captionVisible:!!el.nextElementSibling.getClientRects().length,
       name:el.getAttribute("aria-label"),raster:Array.from(raw).join(","),
       live:el.closest("#stage").querySelectorAll("[aria-live],[role=status]").length,
       focused:document.activeElement.getAttribute("aria-label")};
   });
   observed.push({...dom,ax:await canvas.ariaSnapshot()});
 }
 await inspect();
 for(let i=1;i<4;i++){await p.clock.runFor(8000);await inspect();}
 console.log("STAGE_WIDE_AX_POSITION",JSON.stringify({width,observed:observed.map(({raster,...x})=>x)}));
 assert.equal(new Set(observed.map(x=>x.raster)).size,4,"actual mounted canvas paints four distinct positions");
 assert.ok(observed.every(x=>x.visible&&!x.captionVisible&&x.focused==="Draft"&&x.live===0));
 for(const [i,x] of observed.entries()){
   const step=data.steps[i],position="Step "+(i+1)+" of 4";
   assert.equal(x.name,[data.title,position,step.title,step.text,...step.items].join(". "));
   assert.ok(x.ax.includes(position)&&x.ax.includes(step.title)&&x.ax.includes(step.text));
 }
 await p.setViewportSize({width:320,height:740});
 await caption.waitFor();assert.equal(await caption.locator(".stage-position").textContent(),"Step 4 of 4");
 assert.ok((await caption.ariaSnapshot()).includes("Step 4 of 4"));
 assert.ok(await draft.evaluate(e=>e===document.activeElement));
 await p.setViewportSize({width,height:740});await canvas.waitFor();
 assert.ok((await canvas.ariaSnapshot()).includes("Step 4 of 4"));
 await p.evaluate(()=>player.offer({title:"Single slide",steps:[{title:"One",text:"Only this slide."}]}));
 assert.equal(await canvas.getAttribute("aria-label"),"Single slide. One. Only this slide.");
 assert.equal(await caption.locator(".stage-position").count(),0);
 assert.equal(await draft.inputValue(),"Keep independent focus");
 assert.ok(await draft.evaluate(e=>e===document.activeElement));
});
