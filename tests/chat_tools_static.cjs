// Native compact Chat tools layout and keyboard reach; no Studio app mount,
// service, conversation data, or action activation.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const {rasterChange,restoredRaster}=require("./support/static_raster.cjs");
const portal=path.resolve(__dirname,"../portal"),source=file=>fs.readFileSync(path.join(portal,file),"utf8");
const css=source("style.css"),markup=source("index.html");
const head=markup.slice(markup.indexOf('<div class="chat-head">'),markup.indexOf('<div id="chat-body">'));
const ids=["top-knowledge","open-work","open-shared","manage-group","expand-chat"];
const labels=["Knowledge","Tasks","Shared","Members","Maximize"];
const nativeChromium=process.env.STUDIO_STATIC_WEBKIT!=="1";
let browser;
before(async()=>browser=await (nativeChromium?chromium:webkit).launch(nativeChromium?{executablePath:process.env.CHROME_PATH}:{}));
after(()=>browser?.close());
for(const width of [320,568,960])for(const scale of [1,2,3])for(const dir of ["ltr","rtl"])
test(`Compact Chat tools ${width}px ${scale}x ${dir}`,async t=>{
  const page=await browser.newPage({viewport:{width,height:180},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
  t.after(()=>page.close());
  const requests=[];
  const html=`<!doctype html><html dir="${dir}"><meta name="viewport" content="width=device-width,initial-scale=1"><style>${css}
    #chat-actions button[data-omit-ink]::after{visibility:hidden!important}
    </style><dialog id="detail" class="channel-chat">${head}<div id="chat-body"><section id="chat"><div id="messages">Fictional conversation</div></section></div></dialog></html>`;
  await page.route("**/*",route=>{requests.push(route.request().url());return route.abort();});
  await page.setContent(html);
  await page.evaluate(async ({ids,scale,chatSize})=>{
    const d=document.querySelector("#detail"),more=document.querySelector("#chat-tools");
    document.querySelector("#person").textContent="Fictional channel";
    document.querySelector("#sector").textContent="Studio";
    document.querySelector("#rail-toggle").hidden=false;
    for(const id of ids)document.getElementById(id).hidden=false;
    // Run the complete actual compactTools setup in the detached document,
    // with just its DOM ID lookup. No unrelated app modules or network;
    // this is the source function itself, not a copied focus handler.
    const start=chatSize.indexOf("function compactTools(modal){");
    const end=chatSize.indexOf("export function sizeChat(",start);
    if(start<0||end<0)throw Error("Compact tools source boundary changed");
    const compactTools=Function("$",chatSize.slice(start,end)+"\nreturn compactTools;")(id=>document.getElementById(id));
    compactTools(d);d.showModal();
    more.setAttribute("aria-expanded","true");
    const nodes=ids.map(id=>document.getElementById(id)),sizes=nodes.map(el=>parseFloat(getComputedStyle(el).fontSize));
    nodes.forEach((el,i)=>el.style.setProperty("font-size",sizes[i]*scale+"px","important"));
    more.focus();
  },{ids,scale,chatSize:source("chat-size.js")});
  const measure=id=>page.evaluate(id=>{
    const el=document.getElementById(id),d=document.querySelector("#detail"),pop=document.querySelector("#chat-actions");
    const r=el.getBoundingClientRect(),pr=pop.getBoundingClientRect(),dr=d.getBoundingClientRect(),s=getComputedStyle(el,"::after");
    const clip={left:Math.max(0,dr.left+d.clientLeft,pr.left+pop.clientLeft),
      right:Math.min(innerWidth,dr.left+d.clientLeft+d.clientWidth,pr.left+pop.clientLeft+pop.clientWidth),
      top:Math.max(0,dr.top+d.clientTop,pr.top+pop.clientTop),
      bottom:Math.min(innerHeight,dr.top+d.clientTop+d.clientHeight,pr.top+pop.clientTop+pop.clientHeight)};
    return {rect:r.toJSON(),popup:pr.toJSON(),dialog:dr.toJSON(),clip,scroll:pop.scrollLeft,
      outer:[d.scrollLeft,d.scrollTop,scrollX,scrollY],overflow:pop.scrollWidth-pop.clientWidth,
      full:r.width>0&&r.height>0&&r.left>=clip.left-.5&&r.right<=clip.right+.5&&r.top>=clip.top-.5&&r.bottom<=clip.bottom+.5,
      hit:el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),
      focus:el===document.activeElement&&el.matches(":focus-visible"),label:s.content,visibility:s.visibility,
      font:parseFloat(s.fontSize),line:parseFloat(s.lineHeight)};
  },id);
  const active=await page.evaluate(ids=>ids.filter(id=>document.getElementById(id).getClientRects().length),ids);
  assert.deepEqual(active,width===320?ids.slice(0,4):ids,"Original phone Maximize visibility and native order");
  const initial=await measure(active[0]);
  const repeat=async id=>{
    // Native scrolling and layout can settle after focus; no test-driven reveal.
    await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
    const m=await measure(id);
    assert.ok(m.full&&m.hit&&m.focus,JSON.stringify({id,m}));
    assert.deepEqual(m.outer,initial.outer,"Tab must not scroll the outer chat/document");
    assert.ok(Math.abs(m.popup.right-initial.popup.right)<.5&&Math.abs(m.popup.left-initial.popup.left)<.5,"Popup stays anchored");
    assert.ok(m.popup.left>=m.dialog.left&&m.popup.right<=m.dialog.right,"Popup stays in the dialog");
    if(scale===1)assert.ok(Math.abs(m.rect.height-50)<.5&&m.overflow<=1&&m.scroll===0,"Normal compact named geometry");
    return m;
  };
  const ink=async(id,m)=>{
    const target=page.locator("#"+id);
    // Use a viewport clip, not locator.screenshot(), which may auto-scroll.
    const clip={x:Math.floor(m.rect.left),y:Math.floor(m.rect.top),
      width:Math.ceil(m.rect.right)-Math.floor(m.rect.left),height:Math.ceil(m.rect.bottom)-Math.floor(m.rect.top)};
    const shot=()=>page.screenshot({clip,animations:"disabled",caret:"hide",scale:"css"});
    const before=await shot();
    await target.evaluate(el=>el.setAttribute("data-omit-ink",""));
    const absent=await shot();
    await target.evaluate(el=>el.removeAttribute("data-omit-ink"));
    const restored=await shot(),delta=await rasterChange(page,before,absent);
    assert.ok(delta.sameSize&&!delta.alphaChanged&&delta.changed>3&&delta.maxRGB>32,JSON.stringify({id,delta}));
    restoredRaster(await rasterChange(page,before,restored));
  };
  for(const id of active){
    await page.keyboard.press("Tab");const m=await repeat(id);
    assert.equal(m.label,JSON.stringify(labels[ids.indexOf(id)]));
    assert.equal(m.visibility,"visible");assert.equal(m.font,12*scale);
    // Check all actual generated glyphs at the most constrained scale,
    // and the final (formerly clipped) tool in every other layout.
    if(width===320&&scale===3||id===active.at(-1))await ink(id,m);
  }
  const last=await measure(active.at(-1));
  if(last.overflow>1){
    // A deliberate horizontal reader move while the last tool owns focus
    // must remain; only a new keyboard visit should reveal its new target.
    await page.mouse.move(last.popup.x+last.popup.width/2,last.popup.y+last.popup.height/2);
    const distance=last.overflow+10;
    await page.mouse.wheel(dir==="ltr"?-distance:distance,0);
    // Native WebKit may coast after the first scroll sample. Wait for the
    // requested start edge, then verify that focus does not pull it back.
    await page.waitForFunction(id=>Math.abs(document.querySelector("#chat-actions").scrollLeft)<=1&&
      document.activeElement.id===id,active.at(-1));
    const moved=await measure(active.at(-1));
    await page.waitForTimeout(100);
    const settled=await measure(active.at(-1));
    assert.ok(Math.abs(settled.scroll-last.scroll)>4&&Math.abs(settled.scroll)<=1&&settled.focus,JSON.stringify({last,moved,settled}));
    assert.deepEqual(settled.outer,initial.outer);
  }
  for(const id of active.slice(0,-1).reverse()){
    await page.keyboard.press("Shift+Tab");await repeat(id);
  }
  await page.keyboard.press("Shift+Tab");
  assert.equal(await page.evaluate(()=>document.activeElement.id),"chat-tools");
  assert.deepEqual(requests,[]);
});
