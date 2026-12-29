// Offline static alternate-results reading. Exact portal shell markup and CSS,
// no application script, activated control, data read, or external request.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test");
const {chromium}=require("playwright-core");
const root=path.join(__dirname,"../portal");
const css=["style.css","knowledge.css"].map(f=>fs.readFileSync(path.join(root,f),"utf8")).join("\n");
const shell=fs.readFileSync(path.join(root,"index.html"),"utf8").match(/<dialog id="knowledge"[\s\S]*?<\/dialog>/)[0];
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(()=>browser?.close());
for(const [width,height,scale,missingTitleGeometry=false] of [[1180,220,1],[1180,220,2],[1180,240,2],[1180,340,2],[1180,340,3],[1180,700,1],[1180,700,2],[320,340,2],[568,320,2],[1180,700,1,true]])
for(const forced of ["none","active"])test("Knowledge selected · alternate result reading "+width+"x"+height+" text="+scale+" "+forced+(missingTitleGeometry?" missing title geometry":""),async t=>{
  const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
  t.after(()=>p.close());const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  await p.emulateMedia({forcedColors:forced});
  await p.setContent('<!doctype html><html lang="en"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style>'+shell+'</html>');
  await p.evaluate(scale=>{
    const d=document.querySelector("#knowledge"),q=s=>d.querySelector(s);
    d.classList.add("kb-selected");q("#knowledge-back").hidden=false;
    q("#knowledge-filters").innerHTML=["All","Methods","Tools","Notes","Guides"].map(s=>'<button type="button">'+s+'</button>').join("");
    q("#knowledge-counts").hidden=false;q("#knowledge-summary").textContent="123 results · Studio";
    q("#knowledge-issues").hidden=false;q("#knowledge-issues").textContent="15 disputed";
    q("#knowledge-list").innerHTML=[1,2,3].map(i=>'<article class="kb-entry"><button type="button" class="kb-card" id="reference-'+i+'" '+(i===1?'aria-current="true"':'')+'><span class="kb-tags"><span class="kb-status reference">Reference</span><span class="kb-kind">Guide</span></span><strong>Fictional educational reference '+i+'</strong><span class="kb-summary">Introductory reading notes.</span><span class="kb-meta">Public guide</span></button><div class="kb-row"><button type="button">Evidence</button><button type="button">Source</button></div></article>').join("");
    q("#knowledge-detail").innerHTML='<h3>Fictional current reference</h3><p class="kb-text">'+("Educational reading context. ".repeat(120))+'</p>';
    d.showModal();
    const nodes=[d,...d.querySelectorAll("*")],sizes=nodes.map(e=>parseFloat(getComputedStyle(e).fontSize));
    if(scale!==1)nodes.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));
    window.activations=[];for(const type of ["click","submit","input","change"])d.addEventListener(type,e=>{activations.push(type);e.preventDefault();});
    q("#knowledge-detail").scrollTop=60;
  },scale);
  const close=p.locator("#knowledge-close"),card=p.locator("#reference-2");
  const header=()=>close.evaluate(e=>{const r=e.getBoundingClientRect();return {top:r.top,bottom:r.bottom,hit:e.contains(document.elementFromPoint((r.left+r.right)/2,(r.top+r.bottom)/2)),detail:document.querySelector("#knowledge-detail").scrollTop,dialog:e.closest("dialog").scrollTop};});
  const initial=await header();assert.ok(initial.hit&&initial.top>=0&&initial.bottom<=height);
  if(width<=568){
    assert.equal(await p.locator(".kb-browser").isVisible(),false);
    await close.focus();await p.keyboard.press("Tab");
    assert.equal(await card.evaluate(e=>e===document.activeElement),false);
  }else{
    // Real sequential focus from the visible header through current filters,
    // original card and its controls to the second exact result.
    await close.focus();
    for(let i=0;i<16&&!await card.evaluate(e=>e===document.activeElement);i++)await p.keyboard.press("Tab");
    assert.ok(await card.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")));
    const native=await header();
    // Native focus must not scroll the entire dialog/header out of sight.
    if(missingTitleGeometry)await card.locator("strong").evaluate(el=>el.style.setProperty("font-size","0px","important"));
    const readable=await card.locator("strong").evaluate(el=>{
      const pane=el.closest("#knowledge-results"),browser=pane.closest(".kb-browser"),text=el.firstChild;
      const bounds=e=>{const r=e.getBoundingClientRect(),top=r.top+e.clientTop;return {top,bottom:top+e.clientHeight};};
      const visible=()=>{const p=bounds(pane),b=bounds(browser);return {top:Math.max(0,p.top,b.top),bottom:Math.min(innerHeight,p.bottom,b.bottom)};};
      const failures=[];
      for(const m of text.data.matchAll(/\S+/g)){
        const range=document.createRange();range.setStart(text,m.index);range.setEnd(text,m.index+m[0].length);
        const pieces=()=>[...range.getClientRects()].filter(r=>r.width&&r.height);
        if(!pieces().length)failures.push({word:m[0],missingGeometry:true});
        for(let i=0;i<pieces().length;i++){
          for(const scroller of [pane,browser]){
            const r=pieces()[i],b=bounds(scroller),delta=r.top<b.top?Math.floor(r.top-b.top):r.bottom>b.bottom?Math.ceil(r.bottom-b.bottom):0;
            if(delta)scroller.scrollBy({top:delta,behavior:"instant"});
          }
          const r=pieces()[i],b=visible();
          if(r.top<b.top-.5||r.bottom>b.bottom+.5||!el.contains(document.elementFromPoint((r.left+r.right)/2,(r.top+r.bottom)/2)))
            failures.push({word:m[0],glyph:r.height,visible:b.bottom-b.top,top:r.top,bottom:r.bottom,clip:b});
        }
      }
      return {failures,focus:el.parentElement===document.activeElement,horizontal:pane.scrollWidth<=pane.clientWidth&&browser.scrollWidth<=browser.clientWidth};
    });
    assert.ok(native.hit&&native.top===initial.top&&native.dialog===initial.dialog&&readable.focus&&readable.horizontal,JSON.stringify({initial,native,readable}));
    assert.deepEqual(readable.failures,missingTitleGeometry?["Fictional","educational","reference","2"].map(word=>({word,missingGeometry:true})):[],JSON.stringify(readable));
    assert.equal((await header()).detail,initial.detail);
    // Return through native navigation without changing the current detail reading.
    for(let i=0;i<16&&!await close.evaluate(e=>e===document.activeElement);i++)await p.keyboard.press("Shift+Tab");
    assert.ok(await close.evaluate(e=>e===document.activeElement));
    assert.equal((await header()).detail,initial.detail);
  }
  assert.deepEqual(await p.evaluate(()=>activations),[]);assert.deepEqual(requests,[]);
});
