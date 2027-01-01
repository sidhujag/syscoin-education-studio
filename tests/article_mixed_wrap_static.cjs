// Detached fictional article/excerpt prose. No app, actual records, requests or actions.
const {before,after,test}=require("node:test");
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {chromium,webkit}=require("playwright-core");
const {rasterChange}=require("./support/static_raster.cjs");
const css=["style","apps"].map(f=>fs.readFileSync(path.resolve(__dirname,"../portal",f+".css"),"utf8")).join("\n");
const W=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
const mixed="Fictional  sample begins.\nשלום 42!  مرحبا 27!\n日本語の例と  English text.\nFinal  sample.";
const ordinary="English sample.\nשלום 42!\nمرحبا 27!\n  Final sample.  ";
for(const [width,scale,dir] of [[240,3,"ltr"],[280,3,"ltr"],[320,3,"ltr"],[361,3,"ltr"],[420,3,"ltr"],[480,3,"ltr"],[320,3,"rtl"],[320,1,"ltr"],[320,1,"rtl"],[1180,1,"ltr"],[1180,1,"rtl"]])for(const variant of ["article","excerpt"])
test("Static mixed paragraph paint "+[width,scale,dir,variant].join(" "),async t=>{
  const height=1000,p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
  t.after(()=>p.close());const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  const content=variant==="article"?'<article class="ap-article"><h4>Fictional title</h4><p id="prose"></p></article>':'<ol class="ap-records ap-articles"><li><h4>Fictional title</h4><p id="prose"></p></li></ol>';
  await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><main class="ap-panel" style="height:'+height+'px"><div class="ap-scroll" style="grid-row:3"><div class="ap-content"><div class="ap-result">'+content+'</div></div></div></main></html>');
  const text=scale===3?mixed:ordinary,field=p.locator("#prose");
  await field.evaluate(async(e,{text,scale})=>{
    e.textContent=text;e.style.fontSize=parseFloat(getComputedStyle(e).fontSize)*scale+"px";
    // Allow native bidi wrapping and its paint to settle before measuring.
    await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
  },{text,scale});
  const measure=()=>field.evaluate(e=>{
    const n=e.firstChild,s=getSelection(),para=e.getBoundingClientRect(),card=e.closest(".ap-result").getBoundingClientRect();
    const rect=(start,end)=>{const q=new Range();q.setStart(n,start);q.setEnd(n,end);return q.getBoundingClientRect().toJSON();};
    const marks=[];for(const m of n.textContent.matchAll(/\S/gu)){
      const r=rect(m.index,m.index+m[0].length);
      marks.push({glyph:m[0],offset:m.index,r,hit:r.width>0&&r.height>0&&e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))});
    }
    // The first exclamation must be visibly separate from the adjacent digits.
    const index=n.textContent.indexOf("42!"),bang=rect(index+2,index+3),digits=rect(index,index+2);
    return {text:n.data,whiteSpace:getComputedStyle(e).whiteSpace,card:card.toJSON(),para:para.toJSON(),
      marks,bang,digits,scroll:document.documentElement.scrollWidth,selection:s.toString()};
  });
  const g=await measure();assert.equal(g.text,text);assert.equal(g.whiteSpace,"pre-wrap");
  assert.ok(g.marks.every(x=>x.hit)&&g.scroll<=width+1,JSON.stringify(g));
  assert.ok(g.bang.width>0&&g.bang.height>0&&g.bang.right<=g.digits.left+1,JSON.stringify({bang:g.bang,digits:g.digits}));
  const selection=await field.evaluate(e=>{
    const n=e.firstChild,s=getSelection();s.setBaseAndExtent(n,n.length-1,n,1);
    const result={text:s.toString(),same:s.anchorNode===n&&s.focusNode===n,anchor:s.anchorOffset,focus:s.focusOffset};
    s.removeAllRanges();return result;
  });
  assert.deepEqual(selection,{text:text.slice(1,-1),same:true,anchor:text.length-1,focus:1});
  const shot=()=>p.screenshot({scale:"css",animations:"disabled",caret:"hide"}),shown=await shot();
  await field.evaluate(e=>e.style.visibility="hidden");
  const hidden=await shot();await field.evaluate(e=>e.style.removeProperty("visibility"));
  const card={left:g.card.left,right:g.card.right,top:g.card.top,bottom:g.card.bottom};
  const delta=await rasterChange(p,shown,hidden,card),bang=await rasterChange(p,shown,hidden,g.bang);
  assert.ok(delta.sameSize&&!delta.alphaChanged&&delta.insideChanged>40&&delta.insideMaxRGB>32,JSON.stringify(delta));
  assert.ok(bang.sameSize&&!bang.alphaChanged&&bang.insideChanged>3&&bang.insideMaxRGB>24,"The exclamation has independently painted ink: "+JSON.stringify(bang));
  if(dir==="ltr"){
    assert.ok(delta.outsideMaxRGB<=2,"No prose ink outside the card: "+JSON.stringify(delta));
  }else{
    // The prior RTL Japanese line has a small existing WebKit overhang at
    // 320px/3x. Compare to the exact old alignment without masking any ink.
    await field.evaluate(e=>e.style.textAlign="left");
    const oldShown=await shot();await field.evaluate(e=>e.style.visibility="hidden");const oldHidden=await shot();
    await field.evaluate(e=>{e.style.removeProperty("visibility");e.style.removeProperty("text-align");});
    const old=await rasterChange(p,oldShown,oldHidden,card);
    assert.ok(delta.outsideMaxRGB<=old.outsideMaxRGB,"RTL card spill must not regress: "+JSON.stringify({delta,old}));
  }
  assert.deepEqual(requests,[]);
});
