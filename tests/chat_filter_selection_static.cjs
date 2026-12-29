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
  const b=p.getByRole("button",{name:"All",exact:true});
  const sample=()=>b.evaluate(e=>{const c=getComputedStyle(e),r=e.getBoundingClientRect();return {bg:c.backgroundColor,fg:c.color,line:c.textDecorationLine,rect:[r.x,r.y,r.width,r.height],focused:document.activeElement===e};});
  const shot=()=>b.screenshot({animations:"disabled",scale:"css"});
  assert.equal(await b.getAttribute("aria-pressed"),"true");
  const selected=await sample(),a=await shot();
  assert.ok(!selected.focused);
  if(forcedColors==="active"){
    assert.equal(selected.line,"underline");
    // Isolate the marker in the same selected semantic state. Native
    // engines may use opaque versus transparent computed backgrounds for
    // different pressed states even when their visible paint is identical.
    await b.evaluate(e=>e.style.setProperty("text-decoration-line","none","important"));
    const suppressed=await sample(),change=await rasterChange(p,a,await shot());
    assert.equal(await b.getAttribute("aria-pressed"),"true");
    assert.equal(suppressed.line,"none");
    assert.equal(suppressed.fg,selected.fg);
    assert.deepEqual(suppressed.rect,selected.rect);
    assert.ok(!suppressed.focused&&change.sameSize&&!change.alphaChanged&&change.changed>5&&change.maxRGB>=128,JSON.stringify({selected,suppressed,change}));
    await b.evaluate(e=>e.style.removeProperty("text-decoration-line"));
    restoredRaster(await rasterChange(p,a,await shot()));
  }else{
    assert.equal(selected.line,"none");
  }
  // The real unselected static state must not display the marker. Ordinary
  // colors still distinguish selection using the actual painted difference.
  await b.evaluate(e=>e.setAttribute("aria-pressed","false"));
  const unselected=await sample(),z=await shot();
  assert.equal(unselected.line,"none");
  assert.deepEqual(selected.rect,unselected.rect);
  assert.ok(!unselected.focused);
  if(forcedColors==="none"){
    const change=await rasterChange(p,a,z);
    assert.ok(change.sameSize&&!change.alphaChanged&&change.changed>5&&change.maxRGB>=20,JSON.stringify(change));
  }
  await b.evaluate(e=>e.setAttribute("aria-pressed","true"));
  restoredRaster(await rasterChange(p,a,await shot()));
  assert.deepEqual(requests,[]);
});
