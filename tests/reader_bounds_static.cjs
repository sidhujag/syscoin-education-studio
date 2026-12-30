// Real detached geometry only: one explicit reader, not an application.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const root=path.resolve(__dirname,"../portal"),source=name=>fs.readFileSync(path.join(root,name),"utf8");
const ui="data:text/javascript;base64,"+Buffer.from(source("ui.js")).toString("base64");
const participant=source("participants.js"),work=source("worklog.js"),files=source("thread-files.js");
const workBinding=work.match(/  function readingBounds\(\)\{[^\n]+\}\n  function fullyVisible\(el\)\{[^\n]+\}/)[0];
const fileBinding=files.match(/  function fullyVisible\(el\)\{[^\n]+\}/)[0];
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(()=>browser?.close());

test("All three local readers use the same exact single-port geometry",()=>{
  assert.match(participant,/readerBounds as visibleBounds,fullyInReader as fullyVisible/);
  assert.doesNotMatch(participant,/function (visibleBounds|fullyVisible)\(/);
  assert.equal(workBinding.trim(),"function readingBounds(){return readerBounds(embedded?null:root);}\n  function fullyVisible(el){return fullyInReader(el,embedded?null:root);}");
  assert.equal(fileBinding.trim(),"function fullyVisible(el){return fullyInReader(el,root);}");
});
for(const dir of ["ltr","rtl"])for(const width of [320,920])test("Exact reader box parity, nested scroll and zero rectangles "+dir+" "+width,async t=>{
  const page=await browser.newPage({viewport:{width,height:320},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
  t.after(()=>page.close());const requests=[];await page.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  await page.setContent(`<!doctype html><html dir="${dir}"><meta name="viewport" content="width=device-width,initial-scale=1"><style>
    *{box-sizing:border-box}[hidden]{display:none!important}body{margin:0;height:900px}#outer{position:absolute;top:22.5px;left:20px;width:175px;height:175px;direction:ltr;border:5px solid;padding:11px;overflow:auto}
    #inner{position:relative;width:250px;height:155px;direction:${dir};border:7px solid;padding:9px;overflow:auto;margin-inline-start:15px}
    #content{position:relative;width:360px;height:510px}span{position:absolute;display:block;width:52px;height:26px;background:#684;color:white;overflow:hidden}
    #first{top:0;left:4px}#next{top:41px;left:116px}#end{top:0;right:4px}#middle{top:150px;left:120px}
    #fraction{top:34px;left:-.25px}#bottom{top:440px;right:4px}#zero{width:0;height:0;left:0;top:0}#outside{position:absolute;top:280px;left:18px}
  </style><div id="outer"><div id="inner"><div id="content"><span id="first">First</span><span id="next">Next</span><span id="end">End</span><span id="middle">Middle</span><span id="fraction">Edge</span><span id="bottom">Bottom</span><span id="zero"></span><span id="hidden" hidden></span></div></div></div><span id="outside">Outside</span></html>`);
  await page.evaluate(async ({ui,workBinding,fileBinding})=>{
    const {readerBounds,fullyInReader,elementPlacement}=await import(ui),outer=document.querySelector("#outer"),inner=document.querySelector("#inner");
    // The three former independent formulas are retained as a comparison
    // oracle; the candidate wrappers below are extracted from current source.
    function participantBounds(pane){
      const r=pane?.getBoundingClientRect(),top=r?r.top+pane.clientTop:0,left=r?r.left+pane.clientLeft:0;
      return {top:Math.max(0,top),bottom:Math.min(innerHeight,r?top+pane.clientHeight:innerHeight),
        left:Math.max(0,left),right:Math.min(innerWidth,r?left+pane.clientWidth:innerWidth)};
    }
    function participantFull(control,pane){
      const r=control.getBoundingClientRect(),b=participantBounds(pane);
      return r.width>0&&r.height>0&&r.top>=b.top&&r.bottom<=b.bottom&&r.left>=b.left&&r.right<=b.right;
    }
    function workBounds(root,embedded){
      const r=root.getBoundingClientRect(),top=embedded?0:r.top+root.clientTop,left=embedded?0:r.left+root.clientLeft;
      return {top:Math.max(0,top),bottom:Math.min(innerHeight,embedded?innerHeight:top+root.clientHeight),
        left:Math.max(0,left),right:Math.min(innerWidth,embedded?innerWidth:left+root.clientWidth)};
    }
    function workFull(el,root,embedded){
      const r=el.getBoundingClientRect(),b=workBounds(root,embedded);
      return r.width>0&&r.height>0&&r.left>=b.left&&r.right<=b.right&&r.top>=b.top&&r.bottom<=b.bottom;
    }
    function fileFull(el,root){
      const r=el.getBoundingClientRect(),b=root.getBoundingClientRect();
      const left=b.left+root.clientLeft,top=b.top+root.clientTop;
      return r.width>0&&r.height>0&&r.left>=Math.max(0,left)&&r.right<=Math.min(innerWidth,left+root.clientWidth)&&
        r.top>=Math.max(0,top)&&r.bottom<=Math.min(innerHeight,top+root.clientHeight);
    }
    const workFor=(root,embedded)=>Function("root","embedded","readerBounds","fullyInReader",workBinding+"\nreturn {readingBounds,fullyVisible};")(root,embedded,readerBounds,fullyInReader);
    const fileFor=root=>Function("root","fullyInReader",fileBinding+"\nreturn fullyVisible;")(root,fullyInReader);
    window.sample=()=>{
      const controls=[...document.querySelectorAll("span")],states=[];
      for(const pane of [outer,inner,null])for(const el of controls){
        const old=participantFull(el,pane),actual=fullyInReader(el,pane),b=readerBounds(pane);
        if(JSON.stringify(b)!==JSON.stringify(participantBounds(pane))||old!==actual)throw Error("participant "+el.id);
        const root=pane||inner,embedded=!pane,work=workFor(root,embedded);
        if(JSON.stringify(work.readingBounds())!==JSON.stringify(workBounds(root,embedded))||work.fullyVisible(el)!==workFull(el,root,embedded)||actual!==work.fullyVisible(el))throw Error("work "+el.id);
        if(pane&&(fileFor(pane)(el)!==fileFull(el,pane)||actual!==fileFull(el,pane)))throw Error("files "+el.id);
        states.push({port:pane?.id||"viewport",id:el.id,full:actual,all:elementPlacement(el)?.full||false});
      }
      return {states,inner:inner.scrollTop,outer:outer.scrollTop,zero:controls.filter(e=>e.id==="hidden"||e.id==="zero").map(e=>e.getBoundingClientRect().toJSON())};
    };
  },{ui,workBinding,fileBinding});
  const before=await page.evaluate(()=>sample());
  assert.ok(before.states.some(s=>s.full)&&before.states.some(s=>!s.full));
  assert.ok(before.states.some(s=>s.port==="inner"&&s.full&&!s.all),"Do not substitute all-ancestor placement for the existing local reader contract");
  assert.ok(before.states.filter(s=>s.id==="zero"||s.id==="hidden").every(s=>!s.full));
  const point=await page.evaluate(()=>{const a=document.querySelector("#outer").getBoundingClientRect(),b=document.querySelector("#inner").getBoundingClientRect();return [(Math.max(a.left,b.left)+Math.min(a.right,b.right))/2,(Math.max(a.top,b.top)+Math.min(a.bottom,b.bottom))/2];});
  await page.mouse.move(...point);await page.mouse.wheel(0,170);
  await page.waitForFunction(()=>document.querySelector("#inner").scrollTop>0);
  const after=await page.evaluate(()=>sample());assert.ok(after.inner>before.inner);assert.notDeepEqual(after.states,before.states);
  await page.evaluate(()=>{document.querySelector("#outer").scrollLeft=document.documentElement.dir==="rtl"?-50:50;window.scrollTo(0,60);});
  assert.ok((await page.evaluate(()=>sample())).states.length===before.states.length);
  assert.deepEqual(requests,[]);
});
