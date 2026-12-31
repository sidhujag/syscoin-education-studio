// Detached native focus/scroll regression. Exact static Knowledge markup,
// CSS and focus helpers, with an inert delayed result instead of app/API code.
const withReaderClientLeft=require("./support/reader_client_left.cjs");
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test");
const {chromium}=require("playwright-core");
const root=path.resolve(__dirname,"..");
const source=name=>fs.readFileSync(path.join(root,"portal",name),"utf8");
const markup=source("index.html").match(/<dialog id="knowledge"[\s\S]*?<\/dialog>/)[0];
const styles=["style.css","knowledge.css"].map(source).join("\n");
const ui=source("ui.js");
const helpers=withReaderClientLeft(ui,["searchResultFocus","elementPlacement","watchFreshTabLanding"].map(name=>
  ui.match(new RegExp("export function "+name+"[\\s\\S]*?\\n}\\n"))[0].replace("export ","")).join("\n"));
const knowledge=source("knowledge.js"),app=source("app.js");
// Bind the same access and conversation checks as an open, standalone owner search.
const binding=[
  "const {allowed,thread}=(()=>{",
  'const session={role:"owner",conversations:true,expires_at:Number.MAX_SAFE_INTEGER},retired=false,state={},selected=null,thread=null;',
  app.match(/^const owner=.*$/m)[0],app.match(/^const conversation=.*$/m)[0],
  app.match(/^function hasRail\([\s\S]*?^\}/m)[0],
  "return {allowed:hasRail,thread:conversation};})();",
  "const session=thread();",knowledge.match(/^  const valid=.*$/m)[0],
  knowledge.match(/^  function revealSearch\([\s\S]*?^  \}/m)[0],
  knowledge.slice(knowledge.indexOf("  const firstResult=()=>"),knowledge.indexOf("  search.onkeydown=e=>"))
].join("\n");
assert.ok(binding.includes("const resultFocus=searchResultFocus"));
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(async()=>{await browser?.close();});

async function evidence({width,height,scale,mode}){
  const page=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
  const requests=[];
  await page.route("**/*",route=>{requests.push(route.request().url());return route.abort();});
  try{
    await page.setContent('<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+styles+'</style>'+markup);
    await page.evaluate(({helpers,binding,scale})=>{
      const box=document.querySelector("#knowledge"),search=box.querySelector("input"),
        list=box.querySelector("#knowledge-list"),status=box.querySelector("#knowledge-status"),
        filters=box.querySelector("#knowledge-filters"),results=box.querySelector("#knowledge-results"),pane=results.parentElement;
      for(const title of ["All","Tools & skills","Notes","Guides"]){
        const b=document.createElement("button");b.textContent=title;filters.append(b);
      }
      const first=document.createElement("button");first.hidden=true;first.textContent="First results";results.prepend(first);
      status.textContent="Searching…";box.showModal();
      const nodes=[box,...box.querySelectorAll("*")],sizes=nodes.map(n=>parseFloat(getComputedStyle(n).fontSize));
      if(scale!==1)nodes.forEach((n,i)=>n.style.setProperty("font-size",sizes[i]*scale+"px","important"));
      search.focus();pane.scrollTop=results.scrollTop=0;
      // The delayed result is an inert stand-in, not a simulated application request.
      const read={};const timer=null;const load=()=>{throw Error("unexpected load");};
      const resultFocus=eval(helpers+"\n"+binding+"\nresultFocus");
      window.finish=()=>{
        list.innerHTML='<article class="kb-entry"><button class="kb-card" data-item="fiction"><strong>Fictional title</strong><span class="kb-summary">A neutral example for layout.</span></button><div class="kb-row"><button>Details</button></div><div class="kb-inline"></div></article>';
        box.querySelector("#knowledge-counts").hidden=false;
        box.querySelector("#knowledge-summary").textContent="1 result · Studio";
        status.textContent="";resultFocus.loaded(read);
      };
      window.sample=()=>{
        const r=pane.getBoundingClientRect();
        return {outer:pane.scrollTop,inner:results.scrollTop,limit:pane.scrollHeight-pane.clientHeight,
          x:(r.left+r.right)/2,y:(r.top+r.bottom)/2,
          focused:document.activeElement===search?"field":document.activeElement===list.querySelector("[data-item]")?"result":"other"};
      };
    },{helpers,binding,scale});
    if(mode!=="baseline")await page.keyboard.press("ArrowDown");
    const before=await page.evaluate(()=>sample());
    assert.equal(before.focused,"field");
    if(["baseline","wheel","renew"].includes(mode)){
      assert.ok(before.limit>0,"actual pending reader has a scroll range");
      // Drive the actual reader to a deterministic edge. A shorter wheel
      // can stop at different native momentum offsets on separate pages.
      await page.evaluate(()=>{
        const pane=document.querySelector(".kb-browser");
        const gate=window.wheelGate={supported:"onscrollend" in pane,wheel:null,ended:null};
        pane.addEventListener("wheel",e=>{
          if(e.isTrusted){gate.wheel=e.timeStamp;gate.ended=null;}
        },{capture:true,passive:true});
        pane.addEventListener("scrollend",e=>{
          if(e.isTrusted&&e.target===pane&&gate.wheel!==null&&e.timeStamp>=gate.wheel){
            const {outer,inner,limit}=sample();
            if(outer>=limit-1)gate.ended=[outer,inner,limit].join(":");
          }
        },{passive:true});
      });
      await page.mouse.move(before.x,before.y);await page.mouse.wheel(0,1000);
      // CSSOM dimensions round separately, so a native edge can be one
      // pixel short of scrollHeight-clientHeight (observed in Chromium).
      // Require the fresh native scrollend at that edge when available.
      // Otherwise confirm a stable edge over rendered frames, restarting
      // the interval whenever the sampled reader offsets change.
      await page.waitForFunction(()=>{
        const {outer,inner,limit}=sample(),now=performance.now(),gate=window.wheelGate;
        const key=[outer,inner,limit].join(":");
        if(gate.edge?.key!==key)gate.edge={key,since:now};
        return gate.wheel!==null&&outer>=limit-1&&
          (gate.supported?gate.ended===key:now-gate.edge.since>=120);
      });
    }else if(mode==="synthetic"){
      await page.locator(".kb-browser").dispatchEvent("wheel",{deltaY:200,bubbles:true});
    }
    const pending=await page.evaluate(()=>sample());
    assert.equal(pending.focused,"field");
    if(["baseline","wheel","renew"].includes(mode)){
      assert.ok(pending.outer>before.outer);
      assert.ok(pending.outer>=pending.limit-1,"native reader reached its edge");
    }
    if(mode==="renew")await page.keyboard.press("ArrowDown");
    await page.evaluate(()=>finish());
    const final=await page.evaluate(()=>sample());
    assert.deepEqual(requests,[]);
    return {pending,final};
  }finally{await page.close();}
}
for(const [width,height,scale] of [[320,180,1],[320,180,2],[320,180,3]]){
  test(`newer trusted wheel owns Knowledge reader at ${width}×${height} ${scale}×`,async()=>{
    const viewport={width,height,scale};
    const baseline=await evidence({...viewport,mode:"baseline"});
    const corrected=await evidence({...viewport,mode:"wheel"});
    assert.equal(corrected.final.focused,"field","late result must not steal field focus");
    assert.deepEqual([corrected.pending.outer,corrected.pending.inner],[baseline.pending.outer,baseline.pending.inner],
      "independent gestures parked the same reader offsets before completion");
    assert.deepEqual([corrected.final.outer,corrected.final.inner],[baseline.final.outer,baseline.final.inner],
      "late completion must not add a focus-driven scroll beyond ordinary reflow");
  });
}
for(const mode of ["normal","synthetic","renew"]){
  test(`explicit ArrowDown still follows its delayed result: ${mode}`,async()=>{
    const result=await evidence({width:320,height:180,scale:2,mode});
    assert.equal(result.final.focused,"result");
  });
}
