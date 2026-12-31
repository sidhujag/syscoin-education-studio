// Detached current Work wait-label presentation; no data reads or actions.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const portal=path.resolve(__dirname,"../portal"),source=fs.readFileSync(path.join(portal,"work.js"),"utf8");
const display=source.slice(source.indexOf("const waitHistoryProjection="),source.indexOf("function workStatus(")).replace("export function","function");
const ui="data:text/javascript;base64,"+fs.readFileSync(path.join(portal,"ui.js")).toString("base64");
const engine=process.env.STUDIO_STATIC_WEBKIT==="1"?webkit:chromium;
let browser;before(async()=>browser=await engine.launch(engine===chromium?{executablePath:process.env.CHROME_PATH}:{}));after(()=>browser?.close());
async function setup(t,ages){
  const page=await browser.newPage({offline:true,serviceWorkers:"block"});t.after(()=>page.close());
  const requests=[];await page.route("**/*",route=>{requests.push(route.request().url());return route.abort()});
  await page.setContent('<!doctype html><details class="trace" id="owner-wait" hidden></details><div id="initiatives"></div>');
  t.after(()=>assert.deepEqual(requests,[]));
  await page.evaluate(async ({display,ui,ages})=>{
    const {$,node,waitTime,selectedChildRange}=await import(ui),rows=ages.map(age=>{const row=node("p"),label=node("span","","Initial");label.dataset.wait=String(100000-age);row.append(label);$("initiatives").append(row);return label;});
    const decisionWait=Function("$","node","waitTime","selectedChildRange","watchWorkReader","focusedDecisionSummary","visibleWorkRead","focusWorkRead",
      display+";return decisionWait;")($,node,waitTime,selectedChildRange,()=>({snapshot:()=>null}),()=>null,()=>false,()=>{throw Error("Unexpected focus handoff");});
    const info={open:ages.length,answered_30d:0,mean_seconds_30d:null,history:[],oldest_at:100000-Math.max(...ages)};
    window.refresh=seconds=>decisionWait(info,100000+seconds,()=> "Fictional reader");
    window.labels=rows;refresh(0);
  },{display,ui,ages});return page;
}

test("Identical passive Work wait labels preserve native text selection and nodes",async t=>{
  const page=await setup(t,Array(6).fill(4980));
  const result=await page.evaluate(()=>{
    const label=labels[0],nodes=labels.map(row=>row.firstChild),selection=getSelection(),range=new Range();
    range.selectNodeContents(label);selection.removeAllRanges();selection.addRange(range);
    const selected=selection.toString(),observer=new MutationObserver(()=>{});
    labels.forEach(row=>observer.observe(row,{childList:true}));
    for(let seconds=5;seconds<60;seconds+=5)refresh(seconds);
    const stable={selection:selection.toString(),same:labels.every((row,i)=>row.firstChild===nodes[i]),writes:observer.takeRecords().length,values:labels.map(row=>row.textContent)};
    refresh(60);const changed={writes:observer.takeRecords().length,values:labels.map(row=>row.textContent)};observer.disconnect();
    return {selected,stable,changed};
  });
  assert.deepEqual(result,{selected:"Waiting 1h 23m",stable:{selection:"Waiting 1h 23m",same:true,writes:0,values:Array(6).fill("Waiting 1h 23m")},
    changed:{writes:6,values:Array(6).fill("Waiting 1h 24m")}});
});

test("Second, hour and day boundaries keep the existing wait labels exact",async t=>{
  const page=await setup(t,[58,3598,86398,4980]);
  const result=await page.evaluate(()=>{
    const snapshot=()=>labels.map(row=>row.textContent);
    const stages=[snapshot()];for(const second of [1,2,3,60]){refresh(second);stages.push(snapshot());}return stages;
  });
  assert.deepEqual(result,[
    ["Waiting 58s","Waiting 59m 58s","Waiting 23h 59m","Waiting 1h 23m"],
    ["Waiting 59s","Waiting 59m 59s","Waiting 23h 59m","Waiting 1h 23m"],
    ["Waiting 1m","Waiting 1h","Waiting 1d 0h","Waiting 1h 23m"],
    ["Waiting 1m 1s","Waiting 1h","Waiting 1d 0h","Waiting 1h 23m"],
    ["Waiting 1m 58s","Waiting 1h","Waiting 1d 0h","Waiting 1h 24m"]
  ]);
});
