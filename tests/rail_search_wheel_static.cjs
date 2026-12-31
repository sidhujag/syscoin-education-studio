// Detached actual Chats rail and delayed search focus helper. Synthetic
// result token only; no app, chat records, network, or navigation action.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const portal=path.resolve(__dirname,"../portal"),read=name=>fs.readFileSync(path.join(portal,name),"utf8");
const html=read("index.html"),css=read("style.css"),source=read("chat-nav.js"),ui=read("ui.js");
const railStart=html.indexOf('<aside id="chat-rail"'),railEnd=html.indexOf("</aside>",railStart)+8;
const boardStart=html.indexOf('<section id="rail-start"',railEnd),boardEnd=html.indexOf("</section>",boardStart)+10;
assert.ok(railStart>=0&&railEnd>railStart&&boardStart>railEnd&&boardEnd>boardStart);
const rail=html.slice(railStart,railEnd).replace('aria-label="Chats" hidden','aria-label="Chats"')
 .replace('src="/syscoin.svg"','src="data:image/svg+xml;base64,'+Buffer.from(read("syscoin.svg")).toString("base64")+'"');
const board=html.slice(boardStart,boardEnd).replace('id="rail-start" hidden','id="rail-start"');
const extract=(text,start,end)=>{
 const a=text.indexOf(start),b=text.indexOf(end,a);assert.ok(a>=0&&b>a,JSON.stringify({start,end}));return text.slice(a,b);
};
const node=ui.match(/export function node\(tag, cls, value\) \{[\s\S]*?\n}/)?.[0].replace(/^export /,"");
const progress=extract(ui,"export function showProgress(","function focusedPostControl(").replace(/^export /,"");
const trim=extract(ui,"export function trimUnicodeWhitespace(value){","\n}\n")+"\n}";
const searchRules=extract(source,"  const searchTooLong=","  function searchState(");
assert.ok(searchRules.includes("function searchProblem("));
const helper=extract(ui,"export function searchResultFocus(","// When a chat control disappears").replace(/^export /,"");
const expand=extract(source,"  function expand(","  for(const button of sections)button.onclick");
const drawRows=extract(source,"  function drawRows(","  function reconcile(");
const focus=extract(source,"  function firstResult(","  async function load(");
const input=extract(source,"  function cancelRead(","  $(\"rail-more\").onclick");
assert.ok(node&&focus.includes("loaded")===false&&focus.includes("searchResultFocus"));
const useWebKit=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>browser=await(useWebKit?webkit:chromium).launch(useWebKit?{}:{executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
async function pageFor(t,width=320,height=180,dir="ltr"){
 const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
 const requests=[],errors=[];p.on("pageerror",error=>errors.push(error.message));
 await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
 t.after(async()=>{await p.close();assert.deepEqual(requests,[]);assert.deepEqual(errors,[]);});
 await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><dialog id="detail" class="with-rail board-only'+(width<860?' rail-only':'')+'" aria-labelledby="rail-title">'+rail+board+'</dialog></html>');
 const script=[node,trim.replace(/^export /,""),progress,helper,`
 const $=id=>document.getElementById(id),rail=$("chat-rail"),query=$("rail-search"),scroller=$("rail-scroll"),modal=$("detail");
 const retry=$("rail-retry"),sections=rail.querySelectorAll(".rail-label h3 button"),rowKeys=new WeakMap();
 let request,timer,loaded,limit,stack,page,signature,expanded,failed,composing=false;
 ${searchRules}
 $("rail-inbox").hidden=true;
 if(innerWidth>=860)$("rail-back").parentElement.append($("rail-close"));
 modal.showModal();
 ${expand}
 ${drawRows}
 function draw(){
  drawRows($("rail-channels"),[],"loading");drawRows($("rail-dms"),[],"No matching people");
 }
 function load(){if(!request)request=new AbortController();}
 ${focus}
 ${input}
 window.fixturePending=()=>!!request;
 window.fixtureWheel=[];
 rail.addEventListener("wheel",e=>fixtureWheel.push({trusted:e.isTrusted,target:e.target.id||e.target.className}),true);
 window.fixtureRelease=()=>{
  const op=request;page={};
  const result=node("button","rail-link","Fictional result");result.type="button";result.dataset.thread="fictional-result";
  $("rail-channels").replaceChildren(result);resultFocus.loaded(op);
 };
 draw();
 `].join("\n");
 await p.addScriptTag({content:script});
 assert.deepEqual(await p.locator("#rail-channels > .rail-empty").allTextContents(),["Loading…"]);
 assert.deepEqual(await p.locator("#rail-dms > .rail-empty").allTextContents(),["No matching people"]);
 return p;
}
async function down(p){
 const q=p.locator("#rail-search");await q.focus();await p.keyboard.type("unique fictional search");
 assert.equal(await p.locator("#rail-room-list [data-thread],#rail-person-list [data-thread]").count(),0);
 await p.keyboard.press("ArrowDown");
 assert.equal(await p.evaluate(()=>fixturePending()),true);
 assert.equal(await q.evaluate(e=>e===document.activeElement),true);
}
async function realWheel(p){
 const measurements=await p.evaluate(()=>{
  const rail=document.querySelector("#chat-rail"),scroller=document.querySelector("#rail-scroll");
  const r=scroller.getBoundingClientRect(),a=rail.getBoundingClientRect();
  const left=Math.max(0,r.left,a.left),right=Math.min(innerWidth,r.right,a.right),top=Math.max(0,r.top,a.top),bottom=Math.min(innerHeight,r.bottom,a.bottom);
  let hit;
  for(let y=Math.ceil(top+2);y<bottom-1&&!hit;y+=3)for(let x=Math.ceil(left+2);x<right-1&&!hit;x+=5)
    if(scroller.contains(document.elementFromPoint(x,y)))hit={x,y};
  return {hit,rail:{top:rail.scrollTop,client:rail.clientHeight,scroll:rail.scrollHeight},inner:{top:scroller.scrollTop,client:scroller.clientHeight,scroll:scroller.scrollHeight}};
 });
 assert.ok(measurements.hit,JSON.stringify(measurements));
 assert.ok(measurements.rail.scroll>measurements.rail.client||measurements.inner.scroll>measurements.inner.client,"Actual loading surface must scroll "+JSON.stringify(measurements));
 await p.mouse.move(measurements.hit.x,measurements.hit.y);await p.mouse.wheel(0,90);
 await p.waitForFunction(({rail,inner})=>document.querySelector("#chat-rail").scrollTop!==rail.top||document.querySelector("#rail-scroll").scrollTop!==inner.top,measurements);
 const after=await p.evaluate(()=>({inner:document.querySelector("#rail-scroll").scrollTop,outer:document.querySelector("#chat-rail").scrollTop,events:fixtureWheel,focus:document.activeElement.id}));
 assert.equal(after.focus,"rail-search",JSON.stringify(after));assert.ok(after.events.some(e=>e.trusted),JSON.stringify(after));
 console.log("WheelMotion",JSON.stringify({measurements,after}));
}
for(const dir of ["ltr","rtl"])test("Delayed rail Down must not override a newer real loading-surface scroll "+dir,async t=>{
 const p=await pageFor(t,320,180,dir);await down(p);await realWheel(p);
 await p.evaluate(()=>fixtureRelease());
 assert.equal(await p.locator("#rail-search").evaluate(e=>e===document.activeElement),true,"A newer genuine scroll supersedes delayed Down");
});
for(const renew of [false,true])test("Uninterrupted or renewed Down still follows the exact first result "+renew,async t=>{
 const p=await pageFor(t);await down(p);
 if(renew){await realWheel(p);await p.keyboard.press("ArrowDown");}
 await p.evaluate(()=>fixtureRelease());
 assert.equal(await p.locator('[data-thread="fictional-result"]').evaluate(e=>e===document.activeElement),true);
});
test("Untrusted wheel does not replace the armed keyboard intent",async t=>{
 const p=await pageFor(t);await down(p);
 await p.locator("#rail-scroll").dispatchEvent("wheel",{deltaY:90});
 assert.ok(await p.evaluate(()=>fixtureWheel.some(e=>!e.trusted)));
 await p.evaluate(()=>fixtureRelease());
 assert.ok(await p.locator('[data-thread="fictional-result"]').evaluate(e=>e===document.activeElement));
});
test("Ordinary desktop pending Down still follows the exact first result",async t=>{
 const p=await pageFor(t,1180,640);await down(p);await p.evaluate(()=>fixtureRelease());
 assert.ok(await p.locator('[data-thread="fictional-result"]').evaluate(e=>e===document.activeElement));
});
