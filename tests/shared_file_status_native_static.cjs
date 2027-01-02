// Native detached Shared reader using exact production modules and synthetic
// document metadata only. No download, link, message or attachment activation.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict"),{before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const portal=path.resolve(__dirname,"../portal"),origin="https://shared-status.example.invalid",html=fs.readFileSync(path.join(portal,"index.html"),"utf8").replace('<script type="module" src="/app.js"></script>',"");
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
async function fixture(t,width){
  const p=await browser.newPage({viewport:{width,height:760},offline:true,reducedMotion:"reduce",serviceWorkers:"block"});
  t.after(()=>p.close());const unexpected=[],errors=[];
  p.on("pageerror",error=>errors.push(error.message));
  await p.route("**/*",r=>{
    const u=new URL(r.request().url());
    if(u.origin===origin&&u.pathname==="/")return r.fulfill({contentType:"text/html",body:html});
    if(u.origin===origin&&/^\/(?:style\.css|participants\.css|knowledge\.css|portraits\.css|call-media\.css|stage\.css|team-board\.css|syscoin\.svg|thread-files\.js|ui\.js|media\.js|document-reader\.js|pdf-reader\.js|chat-size\.js|portrait-image\.js)$/.test(u.pathname))return r.fulfill({path:path.join(portal,u.pathname)});
    unexpected.push(u.href);return r.abort();
  });
  await p.goto(origin);
  await p.evaluate(async()=>{
    const {threadFiles}=await import("/thread-files.js"),d=document.querySelector("#detail"),root=document.querySelector("#side-shared");
    d.dataset.side="shared";d.querySelector("#chat-side").hidden=false;root.hidden=false;d.querySelector("#person").textContent="Fictional reader";d.querySelector("#side-title").textContent="Shared";d.showModal();
    const outside=document.createElement("button");outside.id="outside-reader";outside.textContent="Outside reader";root.before(outside);
    const calls=[],forbidden=[],queue=[];
    const shelf=threadFiles({root,name:()=>"Fictional reader",jump(){forbidden.push("jump");throw Error("Unexpected jump")},api:async(op,body,q)=>{
      const args=new URLSearchParams(q),category=args.get("category");
      if(op!=="thread_files"||body!==null||args.get("member")!=="dm:ren"||!["media","links"].includes(category)||args.has("before")){forbidden.push([op,body,q]);throw Error("Unexpected operation");}
      calls.push(category);
      const next=queue.shift();if(next){if(next.category!==category){forbidden.push(["category",category,next.category]);throw Error("Unexpected category")};return next.promise;}
      return {thread:"dm:ren",category,items:[],before:0};
    }});
    window.fixture={shelf,calls,forbidden,hold(category){
      const pending=Promise.withResolvers();queue.push({category,promise:pending.promise});window.pending=pending;
    },resolve(category,count=0){
      const file=i=>({id:"file-"+i,mime:"application/json",size:13,filename:"report-"+i+".json",sha256:"a".repeat(64)});
      const entry={id:21,member_id:"ren",created_at:1800000021};
      const items=count?[{...entry,...(category==="media"?{media:Array.from({length:count},(_,i)=>file(i))}:{links:Array.from({length:count},(_,i)=>"https://example.invalid/ref-"+i)})}]:[];
      window.pending.resolve({thread:"dm:ren",category,items,before:0});
    }};await shelf.open("dm:ren");
    window.heldStatus=root.querySelector(".shelf-status");
  });
  return {p,unexpected,errors,async verify(calls){
    assert.deepEqual(await p.evaluate(()=>fixture.calls),calls);
    assert.deepEqual(await p.evaluate(()=>fixture.forbidden),[]);
    assert.deepEqual(unexpected,[]);assert.deepEqual(errors,[]);
  }};
}
const media=p=>p.getByRole("tab",{name:"Files & media",exact:true}),links=p=>p.getByRole("tab",{name:"Links",exact:true});
const settled=p=>p.waitForSelector('.shelf-panel[aria-busy="false"]',{state:"attached"});
for(const width of [320,1180])for(const [count,departed] of [[1,false],[2,false],[1,true]])
test(`Shared native status ${width} ${count} document(s) ${departed?"departed":"owned"}`,async t=>{
  const f=await fixture(t,width),p=f.p;
  await links(p).focus();await links(p).press("Enter");await settled(p);
  await p.evaluate(()=>fixture.hold("media"));await media(p).focus();await media(p).press("Enter");
  if(departed){await p.locator("#outside-reader").focus();await media(p).focus();}
  await p.evaluate(count=>fixture.resolve("media",count),count);await settled(p);
  const state=await p.locator(".shelf-status").evaluate(e=>({text:e.textContent,sr:e.classList.contains("sr"),same:e===heldStatus,role:e.getAttribute("role"),focus:document.activeElement.dataset.category}));
  assert.equal(await p.locator(".shelf-entry").count(),count);
  await f.verify(["media","links","media"]);
  assert.deepEqual(state,{text:departed?"":count+" "+(count===1?"attachment":"attachments")+" on this page.",sr:!departed,same:true,role:"status",focus:"media"});
});
for(const width of [320,1180])for(const category of ["media","links"])
test(`Shared native status ${width} ${category} slow error recovery`,async t=>{
  const f=await fixture(t,width),p=f.p,label=category==="media"?"files and media":"links";
  if(category==="media"){await links(p).focus();await links(p).press("Enter");await settled(p);}
  const tab=category==="media"?media(p):links(p),status=p.locator(".shelf-status");
  await p.evaluate(category=>fixture.hold(category),category);await tab.focus();await tab.press("Enter");
  const observed=[await status.textContent()];
  await p.waitForSelector(".shelf-status .still-loading");observed.push(await status.textContent());
  await p.evaluate(()=>pending.reject(Error("Synthetic unavailable page")));await settled(p);observed.push(await status.textContent());
  assert.ok(await p.getByRole("button",{name:"Retry",exact:true}).isVisible());
  await p.evaluate(category=>{fixture.hold(category);window.recovery=fixture.shelf.refresh(true);},category);observed.push(await status.textContent());
  await p.waitForSelector(".shelf-status .still-loading");observed.push(await status.textContent());
  await p.evaluate(category=>fixture.resolve(category),category);await settled(p);observed.push(await status.textContent());
  assert.equal(await p.getByRole("button",{name:"Retry",exact:true}).isVisible(),false);
  await f.verify(category==="media"?["media","links","media","media"]:["media","links","links"]);
  assert.deepEqual(observed,["Loading…","Still loading "+label+"…","Couldn’t load "+label+".","Checking "+label+"…","Still checking "+label+"…",category==="media"?"No files or media yet.":"No links yet."]);
});
