// Detached actual participant root status markup and terminal wording.
// No participant application, reads, account data, operations or activation.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const {rasterChange,restoredRaster}=require("./support/static_raster.cjs");
const portal=path.resolve(__dirname,"../portal");
const css=["style","participants"].map(file=>fs.readFileSync(path.join(portal,file+".css"),"utf8")).join("\n");
const source=fs.readFileSync(path.join(portal,"participants.js"),"utf8");
const html=fs.readFileSync(path.join(portal,"index.html"),"utf8");
const header=html.match(/<header>[\s\S]*?<\/header>/)[0]
  .replace('id="profile" hidden','id="profile"').replace(/(<img[^>]*?) src="[^"]+"/g,"$1");
const root=html.match(/<section id="participant-home" hidden><\/section>/)[0].replace(" hidden","");
const message="This workspace is unavailable.";
// Bind the inert notice to the actual terminal read-only presentation.
assert.ok(source.includes('clear();root.append(notice);notice.textContent="'+message+'"'));
assert.ok(source.includes('node("div","ph-notice");el.setAttribute("role","status")'));
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(()=>browser?.close());
for(const [width,height,scale] of [[320,180,2],[320,180,3],[320,240,2],[568,300,2],[1180,340,1]])
for(const dir of ["ltr","rtl"])for(const forcedColors of ["none","active"])
test("Participant root notice · "+width+"x"+height+" text="+scale+" "+dir+" "+forcedColors,async t=>{
  const page=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block",forcedColors,colorScheme:"dark",reducedMotion:"reduce"});
  t.after(()=>page.close());const requests=[];
  await page.route("**/*",route=>{requests.push(route.request().url());return route.abort();});
  await page.setContent('<!doctype html><html lang="en" dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style>'+header+
    '<main class="shell">'+root.replace('</section>','<div class="ph-notice" role="status">'+message+'</div></section>')+'</main></html>');
  const notice=page.locator("#participant-home > .ph-notice");
  assert.equal(await notice.innerText(),message);
  assert.equal(await notice.getAttribute("role"),"status");
  assert.equal(await notice.getAttribute("tabindex"),null);
  await notice.evaluate((el,scale)=>el.style.setProperty("font-size",parseFloat(getComputedStyle(el).fontSize)*scale+"px","important"),scale);
  // Range geometry and hit testing also pass on transparent text. Check
  // actual foreground ink in representative ordinary-color layouts. Native
  // forced colors can override transparent fill; keep its geometry checks.
  if(forcedColors==="none"&&(height===180&&scale===3||width===1180&&scale===1)){
    const shot=()=>notice.screenshot({animations:"disabled",scale:"css"});
    const original=await notice.evaluate(e=>e.style.cssText),painted=await shot();
    let blank;
    try{
      await notice.evaluate(e=>e.style.setProperty("-webkit-text-fill-color","transparent","important"));
      blank=await shot();
    }finally{await notice.evaluate((e,s)=>e.style.cssText=s,original);}
    const ink=await rasterChange(page,painted,blank);
    assert.ok(ink.sameSize&&!ink.alphaChanged&&ink.changed>20&&ink.maxRGB>32,"Visible notice foreground: "+JSON.stringify(ink));
    restoredRaster(await rasterChange(page,painted,await shot()));
  }
  const result=await notice.evaluate(el=>{
    window.scrollTo({top:0,behavior:"instant"});
    const text=el.firstChild,range=document.createRange();
    let total=0,positive=0,complete=0,hit=0;
    for(let i=0;i<text.length;i++){
      if(/\s/.test(text.data[i]))continue;
      total++;
      range.setStart(text,i);range.setEnd(text,i+1);
      const rects=()=>[...range.getClientRects()].filter(r=>r.width>0&&r.height>0);
      let boxes=rects();if(boxes.length!==1)continue;
      positive++;
      // Only the page scrolls. The terminal notice must not require a
      // nested, unfocusable text scroller to expose any part of its message.
      const b=boxes[0];scrollBy({top:b.top+b.height/2-innerHeight/2,behavior:"instant"});
      boxes=rects();if(boxes.length!==1)continue;
      const z=boxes[0],clip=el.getBoundingClientRect();
      complete+=Number(z.left>=Math.max(0,clip.left)-.6&&z.right<=Math.min(innerWidth,clip.right)+.6&&
        z.top>=Math.max(0,clip.top)-.6&&z.bottom<=Math.min(innerHeight,clip.bottom)+.6);
      hit+=Number(el.contains(document.elementFromPoint(z.left+z.width/2,z.top+z.height/2)));
    }
    return {total,positive,complete,hit,client:el.clientHeight,scroll:el.scrollHeight,inner:el.scrollTop,
      doc:document.documentElement.scrollWidth};
  });
  const expected=Array.from(message).filter(c=>/\S/.test(c)).length;
  assert.equal(result.total,expected);
  assert.ok(result.positive===expected&&result.complete===expected&&result.hit===expected,JSON.stringify(result));
  assert.ok(result.client>0&&result.scroll<=result.client+1&&result.inner===0&&result.doc<=width,JSON.stringify(result));
  await notice.evaluate(el=>el.textContent="");
  assert.equal(await notice.evaluate(el=>el.getBoundingClientRect().height),0);
  assert.deepEqual(requests,[]);
});
