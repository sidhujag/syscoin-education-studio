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
const nativeChromium=process.env.STUDIO_STATIC_WEBKIT!=="1",nativeScrollbar=process.env.STUDIO_STATIC_SCROLLBAR==="1";
let browser;
before(async()=>browser=await (nativeChromium?chromium:webkit).launch(nativeChromium?{executablePath:process.env.CHROME_PATH,
  ...(nativeScrollbar?{ignoreDefaultArgs:["--hide-scrollbars"],args:["--disable-features=OverlayScrollbar"]}:{})}:{}));
after(()=>browser?.close());
const layouts=nativeScrollbar?[[960,120,3]]:[...([320,568,960].flatMap(width=>[1,2,3].map(scale=>[width,180,scale]))),
  ...[320,568,960].map(width=>[width,118,3]),[960,118,1],[960,118,2],[960,140,3],...[119,120,121].map(height=>[960,height,3])];
// Keep the original diagnostics intact and exercise the same popup in
// system colors with a native-sized label, a tall stack and a compact row.
const marked=nativeChromium&&!nativeScrollbar?[[320,180,1,true],[320,180,3,true],[960,118,3,true],[960,180,3,true]]:[];
for(const [width,height,scale,forced] of [...layouts,...marked])for(const dir of ["ltr","rtl"])
test(`Compact Chat tools ${width}px ${height}px ${scale}x ${dir}${forced?" system colors":""}`,async t=>{
  const page=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
  t.after(()=>page.close());
  if(forced)await page.emulateMedia({forcedColors:"active",colorScheme:dir==="rtl"?"light":"dark"});
  const requests=[],errors=[];
  page.on("pageerror",error=>errors.push(error.message));
  const html=`<!doctype html><html dir="${dir}"><meta name="viewport" content="width=device-width,initial-scale=1"><style>${css}
    #chat-actions button[data-omit-ink]::after{visibility:hidden!important}
    #chat-actions button[data-omit-mark]::before{visibility:hidden!important}
    #chat-actions button[data-omit-ring]{outline:none!important}
    #chat-actions button[data-omit-mark][data-omit-ink] svg{visibility:hidden!important}
    </style><dialog id="detail" class="channel-chat">${head}<div id="chat-body"><section id="chat"><div id="messages">Fictional conversation</div></section></div></dialog></html>`;
  await page.route("**/*",route=>{requests.push(route.request().url());return route.abort();});
  await page.setContent(html);
  await page.evaluate(async ({ids,scale,chatSize,ui})=>{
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
    const readerStart=ui.indexOf("export function watchReaderScroll(");
    const readerEnd=ui.indexOf("\n}",readerStart);
    if(readerStart<0||readerEnd<0)throw Error("Reader source boundary changed");
    const watchReaderScroll=Function(ui.slice(readerStart,readerEnd+2).replace("export function","function")+"\nreturn watchReaderScroll;")();
    const compactTools=Function("$","watchReaderScroll",chatSize.slice(start,end)+"\nreturn compactTools;")(
      id=>document.getElementById(id),watchReaderScroll);
    compactTools(d);d.showModal();
    // Open the real presentation-only launcher first, then independently
    // enlarge the named tools, exercising both open and size-change fitting.
    more.focus();
  },{ids,scale,chatSize:source("chat-size.js"),ui:source("ui.js")});
  await page.keyboard.press("Enter");
  await page.evaluate(({ids,scale})=>{
    const nodes=ids.map(id=>document.getElementById(id)),sizes=nodes.map(el=>parseFloat(getComputedStyle(el).fontSize));
    nodes.forEach((el,i)=>el.style.setProperty("font-size",sizes[i]*scale+"px","important"));
  },{ids,scale});
  await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  const launcher=()=>page.evaluate(()=>{
    const e=document.querySelector("#chat-tools"),r=e.getBoundingClientRect(),d=document.querySelector("#detail");
    return {focus:document.activeElement===e,hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),
      expanded:e.getAttribute("aria-expanded"),outer:[d.scrollLeft,d.scrollTop,scrollX,scrollY],lift:document.querySelector("#chat-actions").style.getPropertyValue("--tools-lift")};
  });
  const opened=await launcher();
  assert.ok(opened.focus&&opened.hit&&opened.expanded==="true",JSON.stringify(opened));
  assert.deepEqual(opened.outer,[0,0,0,0],"Opening and enlargement do not scroll the conversation");
  const measure=id=>page.evaluate(id=>{
    const el=document.getElementById(id),d=document.querySelector("#detail"),pop=document.querySelector("#chat-actions");
    const r=el.getBoundingClientRect(),pr=pop.getBoundingClientRect(),dr=d.getBoundingClientRect(),s=getComputedStyle(el,"::after");
    const clip={left:Math.max(0,dr.left+d.clientLeft,pr.left+pop.clientLeft),
      right:Math.min(innerWidth,dr.left+d.clientLeft+d.clientWidth,pr.left+pop.clientLeft+pop.clientWidth),
      top:Math.max(0,dr.top+d.clientTop,pr.top+pop.clientTop),
      bottom:Math.min(innerHeight,dr.top+d.clientTop+d.clientHeight,pr.top+pop.clientTop+pop.clientHeight)};
    const dialogClip={left:Math.max(0,dr.left+d.clientLeft),right:Math.min(innerWidth,dr.left+d.clientLeft+d.clientWidth),
      top:Math.max(0,dr.top+d.clientTop),bottom:Math.min(innerHeight,dr.top+d.clientTop+d.clientHeight)};
    return {rect:r.toJSON(),popup:pr.toJSON(),dialog:dr.toJSON(),dialogClip,clip,scroll:pop.scrollLeft,
      outer:[d.scrollLeft,d.scrollTop,scrollX,scrollY],overflow:pop.scrollWidth-pop.clientWidth,
      full:r.width>0&&r.height>0&&r.left>=clip.left-.5&&r.right<=clip.right+.5&&r.top>=clip.top-.5&&r.bottom<=clip.bottom+.5,
      hit:el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),
      focus:el===document.activeElement&&el.matches(":focus-visible"),label:s.content,visibility:s.visibility,
      font:parseFloat(s.fontSize),line:parseFloat(s.lineHeight)};
  },id);
  const active=await page.evaluate(ids=>ids.filter(id=>document.getElementById(id).getClientRects().length),ids);
  assert.deepEqual(active,width===320?ids.slice(0,4):ids,"Original phone Maximize visibility and native order");
  if(width===960&&height===140&&scale===3){
    // The actual enlarged title can leave insufficient space above the
    // lifted popup at heights other than the original 118px repro.
    await page.evaluate(()=>{const p=document.querySelector("#person");p.style.fontSize=parseFloat(getComputedStyle(p).fontSize)*3+"px";});
    await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
    const hits=await page.evaluate(()=>["chat-tools","rail-toggle","close"].map(id=>{
      const el=document.getElementById(id),r=el.getBoundingClientRect(),points=[];
      for(const y of [r.top+8,r.top+r.height/2,r.bottom-8,r.bottom-3])for(const x of [r.left+8,r.left+r.width/2,r.right-8])
        points.push({x,y,own:el.contains(document.elementFromPoint(x,y))});
      return {id,points};
    }));
    assert.equal(hits.flatMap(b=>b.points).filter(p=>p.own).length,36,JSON.stringify(hits));
    assert.deepEqual((await launcher()).outer,opened.outer);
  }
  const initial=await measure(active[0]);
  const repeat=async id=>{
    // Native scrolling and layout can settle after focus; no test-driven reveal.
    await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
    const m=await measure(id);
    assert.ok(m.full&&m.hit&&m.focus,JSON.stringify({id,m}));
    assert.deepEqual(m.outer,initial.outer,"Tab must not scroll the outer chat/document");
    assert.ok(Math.abs(m.popup.right-initial.popup.right)<.5&&Math.abs(m.popup.left-initial.popup.left)<.5,"Popup stays anchored");
    const b=m.dialogClip;
    assert.ok(m.popup.left>=b.left-.5&&m.popup.right<=b.right+.5&&m.popup.top>=b.top-.5&&
      m.popup.bottom<=b.bottom+.5,JSON.stringify({popup:m.popup,dialogClip:b}));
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
  const readerMark=async(id,before)=>{
    const button=page.locator("#"+id);
    await button.evaluate(e=>e.ariaExpanded="true");
    const after=await repeat(id);
    assert.deepEqual(after.rect,before.rect);
    const r=after.rect,clip={x:Math.floor(r.left),y:Math.floor(r.top),
      width:Math.ceil(r.right)-Math.floor(r.left),height:Math.ceil(r.bottom)-Math.floor(r.top)};
    const {area,interior}=await button.evaluate((e,clip)=>{
      const s=getComputedStyle(e,"::before"),box=e.getBoundingClientRect(),w=parseFloat(s.width),h=parseFloat(s.height);
      const left=(s.direction==="rtl"?box.right-parseFloat(s.right)-w:box.left+parseFloat(s.left))-clip.x;
      const top=box.top+parseFloat(s.top)-clip.y,inset=-parseFloat(getComputedStyle(e).outlineOffset);
      return {area:{left:Math.round(left),top:Math.round(top),right:Math.round(left+w),bottom:Math.round(top+h)},
        interior:{left:Math.round(box.left)-clip.x+inset,right:Math.round(box.right)-clip.x-inset,
          top:Math.round(box.top)-clip.y+inset,bottom:Math.round(box.bottom)-clip.y-inset}};
    },clip);
    const shot=()=>page.screenshot({clip,animations:"disabled",caret:"hide",scale:"css"});
    const current=await shot();
    await button.evaluate(e=>e.setAttribute("data-omit-mark",""));
    const bare=await shot();
    await button.evaluate(e=>e.setAttribute("data-omit-ring",""));
    const unframed=await shot();
    await button.evaluate(e=>e.setAttribute("data-omit-ink",""));
    const empty=await shot();
    await button.evaluate(e=>{e.removeAttribute("data-omit-ring");e.removeAttribute("data-omit-ink");e.removeAttribute("data-omit-mark");e.ariaExpanded="false";});
    const mark=await rasterChange(page,current,bare,area),ink=await rasterChange(page,bare,empty,area);
    const ring=await rasterChange(page,bare,unframed,interior),body=await rasterChange(page,unframed,empty,interior);
    assert.ok(ring.sameSize&&ring.outsideMaxRGB>20,JSON.stringify({id,interior,ring}));
    assert.ok(body.sameSize&&body.insideMaxRGB>20&&body.outsideMaxRGB<=2,JSON.stringify({id,interior,body}));
    assert.ok(mark.sameSize&&mark.insideChanged>=8&&mark.insideMaxRGB>20,JSON.stringify({id,area,mark}));
    assert.ok(ink.sameSize&&ink.insideMaxRGB<=2&&ink.outsideMaxRGB>20,JSON.stringify({id,area,ink}));
  };
  for(const id of active){
    await page.keyboard.press("Tab");const m=await repeat(id);
    if(forced&&ids.indexOf(id)<3)await readerMark(id,m);
    assert.equal(m.label,JSON.stringify(labels[ids.indexOf(id)]));
    assert.equal(m.visibility,"visible");assert.equal(m.font,12*scale);
    if(width===960&&height===118&&scale===3&&id===active[0]){
      assert.ok(!((await launcher()).lift),"Short horizontal row fits below the ordinary header");
      await page.setViewportSize({width,height:180});
      await page.waitForFunction(()=>!document.querySelector("#chat-actions").style.getPropertyValue("--tools-lift"));
      const tall=await measure(id);assert.ok(tall.full&&tall.focus&&tall.hit,JSON.stringify(tall));
      assert.deepEqual(tall.outer,initial.outer);
      assert.ok(tall.popup.bottom<=tall.dialogClip.bottom+.5);
      await page.setViewportSize({width,height});
      await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
      await repeat(id);
      // The title can independently grow the header without resizing the
      // launcher, popup or modal. Its base position must also be observed.
      const header=()=>page.evaluate(()=>{
        const h=document.querySelector(".chat-head"),more=document.querySelector("#chat-tools"),
          popup=document.querySelector("#chat-actions"),d=document.querySelector("#detail");
        const size=e=>{const r=e.getBoundingClientRect();return [r.width,r.height]};
        return {height:h.getBoundingClientRect().height,sizes:[more,popup,d].map(size),
          lift:parseFloat(popup.style.getPropertyValue("--tools-lift"))||0};
      });
      const h0=await header();
      const original=await page.evaluate(()=>{
        const person=document.querySelector("#person"),prior=person.style.fontSize;
        person.style.fontSize=parseFloat(getComputedStyle(person).fontSize)*3+"px";return prior;
      });
      await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
      const h1=await header();
      assert.ok(h1.height>h0.height+5&&h1.lift>h0.lift+5,JSON.stringify({h0,h1}));
      assert.deepEqual(h1.sizes,h0.sizes,"A title-only resize does not resize the existing observed boxes");
      await repeat(id);
      const grid=await page.evaluate(()=>{
        const buttons=["chat-tools","rail-toggle","close"].map(id=>document.getElementById(id));
        const hits=buttons.map(e=>{
          const r=e.getBoundingClientRect(),points=[];
          for(const y of [r.top+8,r.top+r.height/2,r.bottom-8,r.bottom-3])for(const x of [r.left+8,r.left+r.width/2,r.right-8]){
            const hit=document.elementFromPoint(x,y);
            points.push({x,y,own:e.contains(hit),target:hit?.closest("button")?.id||hit?.id||hit?.tagName});
          }
          return {id:e.id,rect:r.toJSON(),points};
        });
        return {hits,popup:document.querySelector("#chat-actions").getBoundingClientRect().toJSON()};
      });
      assert.ok(grid.hits.every(button=>button.points.every(point=>point.own)),JSON.stringify(grid));
      // Press the lower launcher band that previously hit Members. Isolated
      // controls have no action handlers beyond the compact menu itself.
      await page.evaluate(()=>document.addEventListener("click",e=>window.lastToolHit=e.target.closest("button")?.id,{capture:true,once:true}));
      const launcherBox=grid.hits[0].rect;
      await page.mouse.click(launcherBox.x+launcherBox.width/2,launcherBox.bottom-3);
      assert.equal(await page.evaluate(()=>window.lastToolHit),"chat-tools");
      const dismissed=await launcher();
      assert.ok(dismissed.focus&&dismissed.hit&&dismissed.expanded==="false"&&!dismissed.lift,JSON.stringify(dismissed));
      assert.deepEqual(dismissed.outer,initial.outer);
      await page.keyboard.press("Enter");await page.keyboard.press("Tab");await repeat(id);
      await page.evaluate(prior=>document.querySelector("#person").style.fontSize=prior,original);
      await page.waitForFunction(lift=>(parseFloat(document.querySelector("#chat-actions").style.getPropertyValue("--tools-lift"))||0)===lift,h0.lift);
      await repeat(id);
    }
    // Check all actual generated glyphs at the most constrained scale,
    // and the final (formerly clipped) tool in every other layout.
    if(scale===3&&(width===320||width===960&&height===118)||id===active.at(-1))await ink(id,await measure(id));
  }
  // Wait for the actual viewport notification and two native rendering
  // frames, not an assumed wall-clock delay or a successful assertion.
  const settleViewport=async nextHeight=>{
    await page.evaluate(()=>{
      window.compactViewportSettled=false;
      window.addEventListener("resize",()=>requestAnimationFrame(()=>requestAnimationFrame(()=>{
        window.compactViewportSettled=true;
      })),{once:true});
    });
    await page.setViewportSize({width,height:nextHeight});
    await page.waitForFunction(()=>window.compactViewportSettled===true,null,{timeout:10000});
  };
  if(width===960&&scale===3&&[119,120,121].includes(height)){
    const id=active.at(-1);
    await settleViewport(180);
    const before=await measure(id);
    assert.ok(before.full&&before.hit&&before.focus,JSON.stringify(before));
    if(height===120&&!nativeScrollbar){
      // Native secondary press changes neither focus nor reader position;
      // it must not disable ownership of the still-focused command.
      await page.evaluate(()=>{window.records=[];document.querySelector("#chat-actions").addEventListener("pointerdown",
        e=>window.records.push([e.isTrusted,e.button,e.target.id]),{once:true});});
      await page.mouse.click(before.rect.x+before.rect.width/2,before.rect.y+before.rect.height/2,{button:"right"});
      const parked=await measure(id);
      assert.ok(parked.focus&&parked.scroll===before.scroll);
      assert.deepEqual(await page.evaluate(()=>window.records),[[true,2,id]]);
    }
    await settleViewport(118);
    const after=await measure(id);
    assert.ok(after.full&&after.hit&&after.focus,JSON.stringify({before,after}));
    assert.deepEqual(after.outer,before.outer);
    await settleViewport(height);
    await repeat(id);
  }
  const last=await measure(active.at(-1));
  if(nativeScrollbar){
    // A real native scrollbar, not wheel or JS. Headless Chromium's usual
    // default hides the scrollbar, so this separate run explicitly shows it.
    const bar=await page.evaluate(()=>{
      const p=document.querySelector("#chat-actions"),r=p.getBoundingClientRect(),style=getComputedStyle(p);
      const height=p.offsetHeight-p.clientHeight-parseFloat(style.borderTopWidth)-parseFloat(style.borderBottomWidth);
      window.dragEvents=[];
      for(const type of ["pointerdown","pointerup","scroll"])p.addEventListener(type,e=>window.dragEvents.push({type,trusted:e.isTrusted,button:e.button,target:e.target.id}));
      return {r:r.toJSON(),height,width:p.clientWidth,scrollWidth:p.scrollWidth};
    });
    assert.ok(bar.height>0&&last.overflow>4,JSON.stringify(bar));
    const y=bar.r.bottom-bar.height/2-1,thumb=bar.width*bar.width/bar.scrollWidth;
    const start=dir==="ltr"?bar.r.right-thumb/2-1:bar.r.left+thumb/2+1;
    await page.mouse.move(start,y);await page.mouse.down();
    await page.mouse.move(start+(dir==="ltr"?-bar.width/10:bar.width/10),y,{steps:8});await page.mouse.up();
    await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
    const moved=await measure(active.at(-1)),owner=await page.evaluate(()=>document.activeElement.id);
    const events=await page.evaluate(()=>window.dragEvents);
    assert.ok(events.some(e=>e.trusted&&e.type==="pointerdown"&&e.button===0&&e.target==="chat-actions")&&
      events.some(e=>e.trusted&&e.type==="scroll"&&e.target==="chat-actions")&&Math.abs(moved.scroll-last.scroll)>4,
      JSON.stringify({last,moved,events}));
    await settleViewport(180);const grown=await measure(active.at(-1));
    await settleViewport(118);const shrunk=await measure(active.at(-1));
    assert.ok(Math.abs(shrunk.scroll-grown.scroll)<=1,JSON.stringify({moved,grown,shrunk}));
    assert.equal(await page.evaluate(()=>document.activeElement.id),owner);
    assert.deepEqual(shrunk.outer,initial.outer);assert.deepEqual(requests,[]);assert.deepEqual(errors,[]);
    return;
  }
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
    if(width===960&&scale===3&&[119,120,121].includes(height)){
      await settleViewport(180);
      await settleViewport(118);
      const reflowed=await measure(active.at(-1));
      assert.ok(reflowed.focus&&Math.abs(reflowed.scroll)<=1,JSON.stringify({settled,reflowed}));
      assert.deepEqual(reflowed.outer,initial.outer);
      await settleViewport(height);
    }
  }
  for(const id of active.slice(0,-1).reverse()){
    await page.keyboard.press("Shift+Tab");await repeat(id);
  }
  await page.keyboard.press("Shift+Tab");
  const returned=await launcher();assert.ok(returned.focus&&returned.hit&&returned.expanded==="true",JSON.stringify(returned));
  await page.keyboard.press("Escape");
  const closed=await launcher();assert.ok(closed.focus&&closed.hit&&closed.expanded==="false"&&!closed.lift,JSON.stringify(closed));
  assert.deepEqual(closed.outer,initial.outer);
  assert.deepEqual(requests,[]);assert.deepEqual(errors,[]);
});
