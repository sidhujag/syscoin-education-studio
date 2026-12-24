// Actual offline Chromium canvas and original PNG assets; no camera or audio devices.
const {before,after,test}=require("node:test");
const assert=require("node:assert/strict");
const path=require("node:path");
const {chromium}=require("playwright-core");
const origin="https://studio.example.invalid";
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(()=>browser?.close());

async function mount(t){
  const page=await browser.newPage({offline:true,serviceWorkers:"block"}),unexpected=[];
  page.on("pageerror",error=>unexpected.push(error.message));
  t.after(async()=>{await page.close();assert.deepEqual(unexpected,[]);});
  await page.route("**/*",route=>{
    const {origin:host,pathname}=new URL(route.request().url());
    if(host===origin){
      if(pathname==="/")return route.fulfill({contentType:"text/html",body:"<!doctype html><body>"});
      if(["/presence.js","/portrait-image.js"].includes(pathname))
        return route.fulfill({path:path.join(__dirname,"../portal",pathname),contentType:"text/javascript"});
      if(["/p01.png","/team.png"].includes(pathname))
        return route.fulfill({path:path.join(__dirname,"../portal",pathname),contentType:"image/png"});
    }
    unexpected.push(route.request().url());
    return route.abort();
  });
  await page.goto(origin);
  await page.evaluate(async()=>{
    const {createPortrait}=await import("./presence.js"),{portraitImage}=await import("./portrait-image.js");
    window.start=(key,image=portraitImage(key))=>new Promise(resolve=>{
      window.view=createPortrait(image,resolve);
      document.body.replaceChildren(view.canvas);
    });
    window.snapshot=()=>view.canvas.toDataURL();
    window.pixel=(x,y)=>Array.from(view.canvas.getContext("2d").getImageData(x,y,1,1).data).slice(0,3);
  });
  return page;
}

test("The original portrait stays stationary and the neighbouring tiles are never displayed",async t=>{
  const p=await mount(t);
  const states=await p.evaluate(async()=>{
    const out=[];
    for(const key of ["p01","p02","p03","p16"]){
      out.push([await start(key),snapshot(),pixel(0,0)]);
      view.stop();
    }
    return out;
  });
  assert.ok(states.every(s=>s[0]==="portrait"&&s[2].join(",")==="22,30,37"));
  assert.equal(new Set(states.map(s=>s[1])).size,4);
  await p.evaluate(()=>start("p01"));
  const still=await p.evaluate(()=>snapshot());
  await p.waitForTimeout(150);
  assert.equal(await p.evaluate(()=>snapshot()),still);
  assert.equal(await p.locator("video,audio").count(),0);
  await p.evaluate(()=>view.stop());
  assert.deepEqual(await p.evaluate(()=>pixel(640,360)),[22,30,37]);
});

test("Foreign images and invalid tile coordinates never load; broken images fail closed",async t=>{
  const p=await mount(t);
  assert.equal(await p.evaluate(()=>start("p01",{url:"https://foreign.invalid/no.png"})),"error");
  assert.equal(await p.evaluate(()=>start("p02",{url:"/team.png",grid:4,x:4,y:0})),"error");
  await p.route(origin+"/p01.png",route=>route.fulfill({status:404,body:"Unavailable"}));
  assert.equal(await p.evaluate(()=>start("p01")),"error");
  assert.deepEqual(await p.evaluate(()=>pixel(640,360)),[22,30,37]);
});

test("A late image cannot relight a stopped view",async t=>{
  const p=await mount(t);
  let release;
  const entered=new Promise(resolve=>p.route(origin+"/p01.png",async route=>{
    await new Promise(done=>{release=done;resolve();});
    await route.fulfill({path:path.join(__dirname,"../portal/p01.png"),contentType:"image/png"}).catch(()=>{});
  }));
  await p.evaluate(()=>{start("p01");});
  await entered;
  await p.evaluate(()=>view.stop());
  release();
  await p.waitForTimeout(100);
  assert.deepEqual(await p.evaluate(()=>pixel(640,360)),[22,30,37]);
});
