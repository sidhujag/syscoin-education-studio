// Static Conversation history filter only; no app, selection action or data.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const {rasterChange,restoredRaster}=require("./support/static_raster.cjs");
const portal=path.resolve(__dirname,"../portal"),css=fs.readFileSync(path.join(portal,"style.css"),"utf8");
const filter=fs.readFileSync(path.join(portal,"index.html"),"utf8").match(/<div class="segments" id="chat-filter"[^>]*>[\s\S]*?<\/div>/)[0];
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(()=>browser?.close());
for(const [width,scale] of [[320,1],[320,3],[860,1]])
for(const forcedColors of ["none","active"])for(const colorScheme of ["dark","light"])
test("History selected filter · "+width+" text="+scale+" "+forcedColors+" "+colorScheme,async t=>{
  const p=await browser.newPage({viewport:{width,height:520},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
  t.after(()=>p.close());const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  await p.emulateMedia({forcedColors,colorScheme});
  await p.setContent('<!doctype html><html lang="en"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><dialog id="chat-history" open><section class="panel chats">'+filter+'</section></dialog></html>');
  await p.evaluate(scale=>{
    const els=[...document.querySelectorAll("#chat-filter button")],sizes=els.map(e=>parseFloat(getComputedStyle(e).fontSize));
    els.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+"px");document.activeElement?.blur();
  },scale);
  const b=p.getByRole("button",{name:"All",exact:true}),forced=forcedColors==="active";
  assert.equal(await p.evaluate(()=>matchMedia("(forced-colors: active)").matches),forced);
  const sample=()=>b.evaluate(e=>{
    const c=getComputedStyle(e),r=e.getBoundingClientRect();
    return {pressed:e.getAttribute("aria-pressed"),bg:c.backgroundColor,fg:c.color,line:c.textDecorationLine,
      rect:[r.x,r.y,r.width,r.height],focused:document.activeElement===e};
  });
  const shot=()=>b.screenshot({animations:"disabled",scale:"css"});
  const selected=await sample(),a=await shot();
  assert.equal(selected.pressed,"true");assert.equal(selected.focused,false);
  assert.equal(selected.line,forced?"underline":"none");
  const comparePaint=async state=>{
    const change=await rasterChange(p,a,await shot());
    assert.ok(change.sameSize&&!change.alphaChanged&&change.changed>5&&change.maxRGB>=(forced?128:20),
      JSON.stringify({selected,state,change}));
  };
  if(forced){
    // A transparent button can paint the same background as Canvas. Isolate
    // the underline on the selected button with every other style unchanged.
    await b.evaluate(e=>e.style.setProperty("text-decoration-line","none","important"));
    const suppressed=await sample();
    assert.deepEqual(suppressed,{...selected,line:"none"});
    await comparePaint(suppressed);
    await b.evaluate(e=>e.style.removeProperty("text-decoration-line"));
    assert.deepEqual(await sample(),selected);
    restoredRaster(await rasterChange(p,a,await shot()));
  }
  await b.evaluate(e=>e.setAttribute("aria-pressed","false"));
  const unselected=await sample();
  assert.equal(unselected.pressed,"false");assert.equal(unselected.focused,false);
  assert.equal(unselected.line,"none");
  assert.deepEqual(selected.rect,unselected.rect);
  await comparePaint(unselected);
  await b.evaluate(e=>e.setAttribute("aria-pressed","true"));
  restoredRaster(await rasterChange(p,a,await shot()));
  assert.deepEqual(requests,[]);
});
