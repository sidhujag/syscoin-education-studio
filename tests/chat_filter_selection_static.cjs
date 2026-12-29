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
  // Compare the same authored button with changed static semantic state,
  // not two differently sized labels or a focus-ring comparison.
  await b.evaluate(e=>e.setAttribute("aria-pressed","false"));
  const unselected=await sample(),z=await shot(),change=await rasterChange(p,a,z);
  assert.deepEqual(selected.rect,unselected.rect);
  assert.ok(!selected.focused&&!unselected.focused&&change.sameSize&&!change.alphaChanged&&change.changed>5&&change.maxRGB>=(forcedColors==="active"?128:20),JSON.stringify({selected,unselected,change}));
  if(forcedColors==="active"){
    assert.equal(selected.line,"underline");assert.equal(unselected.line,"none");
    assert.equal(selected.bg,unselected.bg);assert.equal(selected.fg,unselected.fg);
  }else{
    assert.equal(selected.line,"none");assert.equal(unselected.line,"none");
    // Ordinary palette difference is verified by the actual raster above;
    // computed colors can still be transitioning at the attribute change.
  }
  await b.evaluate(e=>e.setAttribute("aria-pressed","true"));
  restoredRaster(await rasterChange(p,a,await shot()));
  assert.deepEqual(requests,[]);
});
