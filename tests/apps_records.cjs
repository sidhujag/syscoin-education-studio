// Exercise results through the public panel, with all requests handled in memory.
const {after,before,test}=require("node:test");
const assert=require("node:assert/strict");
const path=require("node:path");
const {chromium}=require("playwright-core");
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(()=>browser?.close());
const site="https://results.example.invalid";

async function mount(t,width,result,{height=width===320?568:846,inline=false,locale}={}){
  const p=await browser.newPage({viewport:{width,height},hasTouch:width<600,offline:true,serviceWorkers:"block",locale});
  p.setDefaultTimeout(3000);
  const errors=[];
  p.on("pageerror",e=>errors.push(e.message));
  t.after(async()=>{await p.close();assert.deepEqual(errors,[]);});
  await p.route("**/*",r=>{
    const url=new URL(r.request().url());
    if(url.origin===site&&url.pathname==="/")return r.fulfill({contentType:"text/html",body:
      '<!doctype html><meta charset="utf-8"><link rel="stylesheet" href="style.css"><link rel="stylesheet" href="apps.css">'+
      '<style>#reading{margin:0 16px 0 60px}#reading:empty{display:none}.apps-host{width:100%;height:100dvh;margin:auto}</style>'+
      '<div id="reading"></div><div class="apps-host" hidden></div>'});
    if(url.origin===site&&/^\/(style.css|apps.css|apps.js|ui.js)$/.test(url.pathname))
      return r.fulfill({path:path.join(__dirname,"../portal",url.pathname)});
    errors.push(url.href);return r.abort();
  });
  await p.goto(site);
  await p.evaluate(async({result,inline})=>{
    const {createApps}=await import("/apps.js"),root=document.querySelector(".apps-host");
    const app={id:"test",revision:"r",name:"Reports",provider:"Lab",enabled:true,permissions:{invoke:true,present:true}};
    const tool={name:"report",title:"Read",version:"v",inputSchema:{type:"object",properties:{}}};
    const destination={thread:"group:1",root:0};
    const record={app:app.id,revision:app.revision,state:"succeeded",present:true,updated:1800000000,...result};
    const card={...record,destination,mode:"snapshot",author:"Ava",name:app.name,provider:app.provider,audience:"Team",event:18};
    window.actions=[];
    const panel=createApps({root,origin:()=>({destination}),show:()=>{root.hidden=false;},hide:()=>{root.hidden=true;},
      api:async({action})=>{
        actions.push(action);
        if(action==="tools")return {items:[tool]};
        if(action==="describe")return {item:tool};
        if(action==="call"||action==="receipt")return {item:record};
        if(action==="preview")return {title:record.summary,audience:"Team",stamp:"1",choices:[]};
        if(action==="shared")return {items:[card]};
        if(action==="catalog")return {items:[app]};
        throw Error("Unexpected "+action);
      }});
    if(inline)panel.card(document.querySelector("#reading"),card);
    else panel.open(app);
  },{result,inline});
  if(!inline){
    await p.getByRole("button",{name:"Run privately"}).click();
    await p.locator(".ap-answer").waitFor();
  }
  return p;
}
async function check(p,tag){
  assert.deepEqual(await p.evaluate(()=>[document.documentElement,...document.querySelectorAll(
    ".ap-content,.ap-values,dt,dd,li,.ap-json,.ap-json pre,.ap-card,.ap-open")].
    filter(el=>el.clientWidth&&el.scrollWidth>el.clientWidth+1).map(el=>el.className||el.tagName)),[]);
  if(process.env.STUDIO_TEST_SHOTS)await p.screenshot({path:path.join(process.env.STUDIO_TEST_SHOTS,tag+".png")});
}
const sample={summary:"Two observations",data:{entries:[
  {reading:0,confirmed:false,annotation:null},{reading:4.1,confirmed:true,annotation:"Good"}
],metadata:{source:"Field notes",changes:["A","B"]}}};

for(const width of [320,390,880,1320]){
  test("Plain answer, typed records and full local JSON at "+width,async t=>{
    const p=await mount(t,width,sample);
    assert.equal(await p.innerText(".ap-answer"),sample.summary);
    assert.deepEqual(await p.locator(".ap-records>li dd").allInnerTexts(),["0","No","Not provided","4.1","Yes","Good"]);
    assert.equal(await p.locator(".ap-json pre:visible").count(),0);
    await check(p,"records-"+width);
    await p.locator(".ap-json summary").click();
    assert.deepEqual(JSON.parse(await p.textContent(".ap-json pre")),sample.data);
    await check(p,"records-json-"+width);
    assert.deepEqual(await p.evaluate(()=>actions),["tools","describe","call"]);
  });
}
test("The inline Open action stays on one line with a long date and opens a saved record",async t=>{
  const p=await mount(t,320,sample,{inline:true});
  const open=p.locator(".ap-open");
  await p.locator(".ap-foot small").evaluate(el=>{el.textContent="Wednesday, September 23, 2026, 11:59 PM";});
  assert.ok(await open.evaluate(el=>{
    const text=document.createRange();text.selectNodeContents(el);
    return text.getClientRects().length===1&&el.offsetHeight>=44;
  }));
  await check(p,"records-inline-320");
  assert.equal(await p.locator(".ap-values").count(),0);
  await open.click();await p.locator(".ap-records").waitFor();
  assert.equal(await p.innerText(".ap-answer"),sample.summary);
  assert.equal(await p.evaluate(()=>actions.includes("call")),false);
});
test("Nested records and raw data stay inert, even in the sharing preview",async t=>{
  const label="<img src=/unwanted>",text="</pre><a href='/unwanted'>"+"z".repeat(200);
  const data={[label]:{child:[{"field":text,"count":0},null,false,["",{},[]]]}};
  const p=await mount(t,320,{summary:"Mixed",data});
  await p.getByRole("button",{name:"Share…"}).click();
  await p.getByRole("button",{name:"Share snapshot"}).waitFor();
  await p.locator(".ap-json summary").click();
  assert.deepEqual(JSON.parse(await p.innerText(".ap-json pre")),data);
  assert.equal(await p.locator(".ap-result img,.ap-result a").count(),0);
  await check(p,"records-preview-320");
  assert.equal(await p.evaluate(()=>actions.includes("share")),false);
});
test("Large replies have a bounded preview and retain the complete data",async t=>{
  const data={points:Array.from({length:400},(_,i)=>[i,false])};
  const p=await mount(t,390,{summary:"Samples",data});
  assert.deepEqual(await p.locator(".ap-result>.ap-values>dt").allTextContents(),["Points"]);
  assert.deepEqual(await p.locator(".ap-result>.ap-values>dd").allTextContents(),["See JSON for details"]);
  assert.ok(await p.locator(".ap-result *").count()<50);
  const {rasterChange,restoredRaster}=require("./support/static_raster.cjs");
  const painted=c=>c.sameSize&&!c.alphaChanged&&c.changed>3&&c.maxRGB>32;
  for(const selector of [".ap-result>.ap-values>dt",".ap-result>.ap-values>dd"]){
    const label=p.locator(selector);assert.equal(await label.count(),1);
    assert.ok(await label.isVisible(),selector+" preview must be visible");
    await label.scrollIntoViewIfNeeded();
    const complete=()=>label.evaluate(el=>{
      const clip={left:0,top:0,right:innerWidth,bottom:innerHeight};
      for(let box=el;box;box=box.parentElement){
        const b=box.getBoundingClientRect(),s=getComputedStyle(box);
        if(box===el||s.overflowX!=="visible"){
          clip.left=Math.max(clip.left,b.left+box.clientLeft);
          clip.right=Math.min(clip.right,b.left+box.clientLeft+box.clientWidth);
        }
        if(box===el||s.overflowY!=="visible"){
          clip.top=Math.max(clip.top,b.top+box.clientTop);
          clip.bottom=Math.min(clip.bottom,b.top+box.clientTop+box.clientHeight);
        }
      }
      const walk=document.createTreeWalker(el,NodeFilter.SHOW_TEXT),range=document.createRange();
      let seen=0;
      for(let n=walk.nextNode();n;n=walk.nextNode()){
        for(const m of n.data.matchAll(/\S/gu)){
          range.setStart(n,m.index);range.setEnd(n,m.index+m[0].length);
          const b=range.getBoundingClientRect();
          if(!b.width||!b.height||b.left<clip.left-.5||b.top<clip.top-.5||
             b.right>clip.right+.5||b.bottom>clip.bottom+.5||
             !el.contains(document.elementFromPoint(b.left+b.width/2,b.top+b.height/2)))return false;
          seen++;
        }
      }
      return seen>0;
    });
    assert.ok(await complete(),selector+" preview text must fit the visible area");
    const parent=p.locator(".ap-result>.ap-values"),original=await parent.evaluate(el=>el.style.cssText);
    try{
      for(const h of [0,8]){
        await parent.evaluate((el,height)=>el.style.cssText="min-height:0;height:"+height+"px;overflow:hidden",h);
        assert.equal(await complete(),false,"Collapsed or partly clipped preview must fail");
      }
    }finally{await parent.evaluate((el,style)=>el.style.cssText=style,original);}
    assert.ok(await complete(),selector+" preview text must recover");
    const shot=()=>label.screenshot({animations:"disabled",scale:"css"});
    const ink=async()=>{
      // Keep the box and background painted so only the label's text can count.
      const before=await shot(),prior=await label.evaluate(e=>{const old=e.style.cssText;e.style.setProperty("-webkit-text-fill-color","transparent","important");return old;});
      try{return await rasterChange(p,before,await shot());}
      finally{await label.evaluate((e,old)=>e.style.cssText=old,prior);}
    };
    const before=await shot(),change=await ink();assert.ok(painted(change),JSON.stringify({selector,change}));
    restoredRaster(await rasterChange(p,before,await shot()));
    for(const style of ["opacity:0!important","background:magenta!important;-webkit-text-fill-color:transparent!important"]){
      const prior=await label.evaluate((e,style)=>{const old=e.style.cssText;e.style.cssText+=";"+style;return old;},style);
      try{const absent=await ink();assert.ok(!painted(absent),"Invisible preview must fail the paint oracle");restoredRaster(absent);}
      finally{await label.evaluate((e,old)=>e.style.cssText=old,prior);}
      restoredRaster(await rasterChange(p,before,await shot()));
    }
  }
  await p.locator(".ap-json summary").click();
  assert.deepEqual(JSON.parse(await p.textContent(".ap-json pre")),data);
  assert.deepEqual(await p.evaluate(()=>actions),["tools","describe","call"]);
});
test("A summary alone needs no record or extra controls",async t=>{
  const p=await mount(t,320,{summary:"Done"});
  assert.equal(await p.innerText(".ap-result"),"Done");
  assert.equal(await p.locator(".ap-json,.ap-values").count(),0);
});
for(const data of [false,0,"","Status text",[],{}]){
  test("A structured result retains "+JSON.stringify(data)+" even without fields",async t=>{
    const p=await mount(t,320,{summary:"From the app",data});
    assert.equal(await p.locator(".ap-json summary").count(),1);
    await p.locator(".ap-json summary").click();
    assert.deepEqual(JSON.parse(await p.textContent(".ap-json pre")),data);
    assert.deepEqual(await p.evaluate(()=>actions),["tools","describe","call"]);
  });
}

const samples=[12,16,9,15,18,14,19];
for(const width of [320,390,880,1320]){
  test("An ordered numeric field keeps every value and the original JSON at "+width,async t=>{
    const data={latency_ms:samples,checks:7},p=await mount(t,width,{summary:"Seven observations",data});
    const plot=p.locator(".ap-plot"),values=p.getByRole("list",{name:"7 values in order"});
    assert.equal(await plot.getAttribute("aria-hidden"),"true");
    assert.equal(await p.locator(".ap-values dt").first().textContent(),"Latency ms");
    assert.deepEqual(await values.getByRole("listitem").allTextContents(),samples.map(String));
    assert.deepEqual(await plot.locator(".ap-range span").allTextContents(),["19","9"]);
    assert.equal(await plot.locator("polyline").evaluate(el=>el.points.length),samples.length);
    await check(p,"series-"+width);
    await p.locator(".ap-json summary").click();
    assert.deepEqual(JSON.parse(await p.textContent(".ap-json pre")),data);
    assert.deepEqual(await p.evaluate(()=>actions),["tools","describe","call"]);
  });
}
test("Negative, constant, subnormal and extreme values retain finite plotted coordinates",async t=>{
  const data={change:[-6,0,6,-3],constant:[-4,-4,-4,-4],extreme:[-Number.MAX_VALUE,0,Number.MAX_VALUE,0],
    tiny:[0,Number.MIN_VALUE,0,Number.MIN_VALUE],count:Array.from({length:64},(_,i)=>i)};
  const p=await mount(t,320,{summary:"Ranges",data});
  const lines=await p.locator(".ap-plot polyline").evaluateAll(els=>els.map(e=>Array.from(e.points,v=>v.y)));
  assert.deepEqual(lines.slice(0,4),[[92,50,8,71],[50,50,50,50],[92,50,8,50],[92,8,92,8]]);
  assert.equal(lines[4].length,64);
  assert.equal(await p.locator(".ap-plot").count(),5);
  assert.doesNotMatch(await p.locator(".ap-result").innerHTML(),/NaN|Infinity/);
  await check(p,"series-ranges-320");
});
test("Other shapes stay ordinary values, including strings, invalid numbers and matrix rows",async t=>{
  const data={short:[0,1,2],long:Array(65).fill(1),mixed:[1,2,false,0],strings:[0,"1",2,3],
    missing:[1,2,3,null],nonfinite:[1,2,3,Infinity],notNumber:[1,2,3,NaN],matrix:[samples,samples]};
  const p=await mount(t,390,{summary:"Other inputs",data});
  assert.equal(await p.locator(".ap-plot").count(),0);
  assert.equal(await p.locator(".ap-items").count(),9);
});
test("An inline summary remains compact and the authorized detail shows the supplied series",async t=>{
  const p=await mount(t,320,{summary:"Samples",data:{cost:samples}},{inline:true});
  assert.equal(await p.locator(".ap-series,.ap-json").count(),0);
  assert.deepEqual(await p.evaluate(()=>actions),[]);
  await p.locator(".ap-open").click();await p.locator(".ap-plot").waitFor();
  assert.deepEqual(await p.locator(".ap-series li").allTextContents(),samples.map(String));
  assert.equal(await p.locator("#reading .ap-series").count(),0);
  assert.deepEqual(await p.evaluate(()=>actions),["shared","catalog"]);
});


// Explicit, ordinary columns/rows remain the exact typed payload, not
// markup, a guessed metric or a provider/tool action.
for(const width of [320,1320])test("Data-only tables preserve cells and exact source at "+width,async t=>{
  const data={comparison:{columns:["Agent","Status","Checks","Note"],rows:[
    ["Aster","Working",0,null],["Ada","Waiting",false,"<img src=/unwanted>"],
    ["Kai","Idle",7,""]]}};
  const p=await mount(t,width,{summary:"Team overview",data});
  const table=p.getByRole("table",{name:"Comparison"});
  await table.waitFor();
  assert.deepEqual(await table.getByRole("columnheader").allTextContents(),data.comparison.columns);
  assert.deepEqual(await table.getByRole("cell").allTextContents(),[
    "Aster","Working","0","Not provided","Ada","Waiting","No","<img src=/unwanted>",
    "Kai","Idle","7","Empty text"]);
  assert.equal(await table.locator("img,a,script,button").count(),0);
  await check(p,"table-"+width);
  await p.getByRole("region",{name:"Comparison scroll area"}).focus();
  assert.equal(await p.evaluate(()=>document.activeElement.getAttribute("role")),"region");
  await p.locator(".ap-json summary").click();
  assert.deepEqual(JSON.parse(await p.textContent(".ap-json pre")),data);
  assert.deepEqual(await p.evaluate(()=>actions),["tools","describe","call"]);
});
test("Table scroll instructions follow actual clipping, text size and panel width",async t=>{
  const data={comparison:{columns:["Agent","Status","Note"],rows:[["Aster","Working","Ready"]]}};
  const p=await mount(t,320,{summary:"Team overview",data});
  const region=p.getByRole("region",{name:"Comparison scroll area"});
  const tip=p.getByText("Scroll sideways to see more columns.");
  const clipped=()=>region.evaluate(el=>el.scrollWidth>el.clientWidth+1);
  assert.equal(await clipped(),false);
  assert.equal(await tip.isVisible(),false);
  assert.equal(await region.getAttribute("aria-describedby"),null);
  // Three columns can clip at a larger text size, even though the older
  // column-count heuristic hid this instruction.
  await p.evaluate(()=>document.documentElement.style.fontSize="22px");
  await tip.waitFor({state:"visible"});
  assert.equal(await clipped(),true);
  assert.equal(await region.getAttribute("aria-describedby"),await tip.getAttribute("id"));
  await region.focus();
  await p.keyboard.press("ArrowRight");
  await p.waitForFunction(()=>document.querySelector(".ap-table").scrollLeft>0);
  await p.setViewportSize({width:1320,height:846});
  await tip.waitFor({state:"hidden"});
  assert.equal(await clipped(),false);
  assert.equal(await region.getAttribute("aria-describedby"),null);
  // No stale instructions or focus loss after resizing a visible result.
  assert.ok(await region.evaluate(el=>document.activeElement===el));
  assert.deepEqual(await p.evaluate(()=>actions),["tools","describe","call"]);
});
test("Four compact columns do not need a false scroll affordance",async t=>{
  const data={comparison:{columns:["A","B","C","D"],rows:[[1,2,3,4]]}};
  const p=await mount(t,390,{summary:"Four measures",data});
  const region=p.getByRole("region",{name:"Comparison scroll area"});
  assert.equal(await region.evaluate(el=>el.scrollWidth>el.clientWidth+1),false);
  assert.equal(await p.getByText("Scroll sideways to see more columns.").isVisible(),false);
});

for(const [width,height] of [[320,340],[568,320],[1180,340]])for(const scale of [1,2])test("Saved receipt facts · readable scalar and nested labels at "+width+"x"+height+" text="+scale,async t=>{
  const data={"Measurement":"Recorded reference","Publication":"Historical note","Review status":"Read-only example",
    "Long reference identifier":"LongReferenceIdentifier".repeat(8),"Owner note":"Información pública · 教育資料",
    "Nested details":{"Measurement":"Second recorded reference","Publication":"Archived note"},
    "History":[{"Measurement":"Third recorded reference","Publication":"Another note"}],
    "Comparison":{columns:["Reference","Count"],rows:[["A",0],["B",null]]}};
  const p=await mount(t,width,{summary:"Saved evidence summary",data},{height,inline:true});
  // Open only the existing shared receipt. No private run or form action.
  const open=p.locator(".ap-open");await open.waitFor();await open.press("Enter");
  const facts=p.locator(".ap-result>.ap-values");await facts.waitFor();
  const names=facts.locator(":scope>dt"),values=facts.locator(":scope>dd");
  assert.deepEqual(await names.allTextContents(),Object.keys(data));
  assert.deepEqual((await values.allTextContents()).slice(0,5),Object.values(data).slice(0,5));
  const nested=values.nth(5).locator(".ap-values");
  assert.deepEqual(await nested.locator(":scope>dt").allTextContents(),Object.keys(data["Nested details"]));
  assert.deepEqual(await nested.locator(":scope>dd").allTextContents(),Object.values(data["Nested details"]));
  const history=values.nth(6).locator(".ap-records .ap-values");
  assert.deepEqual(await history.locator(":scope>dt").allTextContents(),Object.keys(data.History[0]));
  assert.deepEqual(await history.locator(":scope>dd").allTextContents(),Object.values(data.History[0]));
  const table=p.getByRole("table",{name:"Comparison"});
  assert.deepEqual(await table.getByRole("columnheader").allTextContents(),data.Comparison.columns);
  assert.deepEqual(await table.getByRole("cell").allTextContents(),["A","0","B","Not provided"]);
  const geometry=async list=>list.evaluate(el=>{
    const label=el.querySelector(":scope>dt"),value=el.querySelector(":scope>dd"),range=document.createRange();
    range.selectNodeContents(label);
    const r=label.getBoundingClientRect(),v=value.getBoundingClientRect(),box=el.getBoundingClientRect();
    return {width:box.width,labelWidth:r.width,labelLeft:r.left,labelRight:r.right,labelBottom:r.bottom,valueLeft:v.left,valueTop:v.top,
      rects:Array.from(range.getClientRects()).filter(r=>r.width&&r.height).length};
  });
  const normal=await geometry(facts),nestedNormal=await geometry(nested),historyNormal=await geometry(history);
  const stacked=value=>value.rects===1&&Math.abs(value.valueLeft-value.labelLeft)<=1&&value.valueTop>=value.labelBottom;
  // A compact receipt also needs room for ordinary words with wider
  // system fonts at the normal text size. Larger result panes keep columns.
  if(width===320)for(const value of [normal,nestedNormal,historyNormal])assert.ok(stacked(value),JSON.stringify(value));
  else assert.ok(Math.abs(normal.labelWidth-(normal.width-12)/3)<=1&&normal.valueLeft>=normal.labelRight,JSON.stringify(normal));
  if(scale===2)await facts.evaluate(el=>{
    const nodes=[el,...el.querySelectorAll("*")],sizes=nodes.map(node=>[node,parseFloat(getComputedStyle(node).fontSize)]);
    for(const [node,size] of sizes)node.style.setProperty("font-size",size*2+"px","important");
  });
  const actual=await geometry(facts),nestedActual=await geometry(nested),historyActual=await geometry(history);
  assert.equal(actual.rects,1,JSON.stringify(actual));
  if(scale===2||width===320){
    for(const value of [actual,nestedActual,historyActual])assert.ok(stacked(value),JSON.stringify(value));
  }else{
    assert.ok(actual.valueLeft>=actual.labelRight&&Math.abs(actual.labelWidth-normal.labelWidth)<=1,JSON.stringify(actual));
    assert.deepEqual(nestedActual,nestedNormal);assert.deepEqual(historyActual,historyNormal);
  }
  assert.deepEqual(await nested.locator(":scope>dd").allTextContents(),Object.values(data["Nested details"]));
  assert.deepEqual(await history.locator(":scope>dd").allTextContents(),Object.values(data.History[0]));
  assert.deepEqual(await table.getByRole("cell").allTextContents(),["A","0","B","Not provided"]);
  assert.ok(await table.evaluate(el=>{const wrap=el.closest(".ap-table");return wrap.clientWidth>0&&wrap.scrollWidth>=wrap.clientWidth;}));
  await check(p,"receipt-facts-"+width+"-"+scale);
  assert.deepEqual(await p.evaluate(()=>actions),["shared","catalog"]);
});

for(const width of [320,1180])test("Pass31 passive saved receipt retains visibly distinct field keys at "+width,async t=>{
  const data={
    first_name:"A", "first name":"B","First name":"C",
    "":"Empty key"," ":"One space","  ":"Two spaces",
    ordinary_field:"Ordinary readable label",
    Label:"Upper", "label ":"Trailing space","label":"Lower",
    nested_details:{sample_id:"First sample","sample id":"Second sample",other_field:"Ordinary nested label"},
    comparison_set:{columns:["Name","Count"],rows:[["First",1]]},
    "comparison set":{columns:["Name","Count"],rows:[["Second",2]]},
    '"first name"':"A literal quoted key",
    items:[{title:"First report",summary:"Reading A"}],
    Items:[{title:"Other report",summary:"Reading B"}],
    article_list:{items:[{title:"Plain report",summary:"Reading C"}]}
  };
  const p=await mount(t,width,{summary:"Saved educational report",data},{inline:true});
  await p.locator(".ap-open").press("Enter");
  const facts=p.locator(".ap-result>.ap-values");await facts.waitFor();
  const keys=await facts.locator(":scope>dt").allInnerTexts();
  const dd=facts.locator(":scope>dd"),values=(await dd.allInnerTexts()).slice(0,10);
  assert.deepEqual(values,Object.values(data).slice(0,10));
  const nested=dd.nth(10).locator(".ap-values");
  const nestedKeys=await nested.locator(":scope>dt").allInnerTexts();
  assert.deepEqual(await nested.locator(":scope>dd").allInnerTexts(),["First sample","Second sample","Ordinary nested label"]);
  const tables=await facts.locator("table").evaluateAll(items=>items.map(t=>({
    label:t.ariaLabel,region:t.closest("[role=region]").ariaLabel,cells:[...t.querySelectorAll("td")].map(td=>td.textContent)
  })));
  await p.locator(".ap-json summary").press("Enter");
  assert.deepEqual(JSON.parse(await p.textContent(".ap-json pre")),data);
  assert.deepEqual(await p.evaluate(()=>[document.documentElement,...document.querySelectorAll(
    ".ap-content,.ap-values,dt,dd,li,.ap-json,.ap-json pre,.ap-card,.ap-open")].
    filter(el=>!el.matches(".ap-articles-label:not(.ap-exact-key)")&&el.clientWidth&&el.scrollWidth>el.clientWidth+1).
    map(el=>el.className||el.tagName)),[]);
  assert.deepEqual(await p.evaluate(()=>actions),["shared","catalog"]);
  assert.deepEqual(keys,['"first_name"','"first\\u0020name"','"First\\u0020name"','""','"\\u0020"','"\\u0020\\u0020"',
    "Ordinary field",'"Label"','"label\\u0020"','"label"',"Nested details",'"comparison_set"','"comparison\\u0020set"','"first name"',
    '"items"','"Items"',"Article list"]);
  // The compact Items heading is normally visually hidden for a titled list.
  // A collision must not hide which of two distinct field keys is being read.
  for(const index of [14,15]){
    const box=await facts.locator(":scope>dt").nth(index).evaluate(el=>({
      width:el.getBoundingClientRect().width,clip:getComputedStyle(el).clipPath
    }));assert.ok(box.width>1&&box.clip==="none",JSON.stringify(box));
  }
  assert.equal(await dd.nth(16).locator(".ap-values > dt").getAttribute("class"),"ap-articles-label");
  assert.deepEqual(await dd.nth(14).locator("h4").allTextContents(),["First report"]);
  assert.deepEqual(await dd.nth(15).locator("h4").allTextContents(),["Other report"]);
  assert.deepEqual(nestedKeys,['"sample_id"','"sample\\u0020id"',"Other field"]);
  assert.deepEqual(tables,[{label:'"comparison_set"',region:'"comparison_set" scroll area',cells:["First","1"]},
    {label:'"comparison\\u0020set"',region:'"comparison\\u0020set" scroll area',cells:["Second","2"]}]);
});

for(const width of [320,1180])test("Independent passive saved receipt Unicode keys have visible labels at "+width,async t=>{
  const data={"xé":"First","xe\u0301":"Second","\u200b":"Zero width space","\u200d":"Zero width joiner"};
  const p=await mount(t,width,{summary:"Saved educational report",data},{inline:true});
  await p.locator(".ap-open").press("Enter");
  const facts=p.locator(".ap-result>.ap-values");await facts.waitFor();
  const keys=await facts.locator(":scope>dt").evaluateAll(items=>items.map(el=>{
    const range=document.createRange();range.selectNodeContents(el);return {text:el.textContent,normalized:el.textContent.normalize("NFC"),width:range.getBoundingClientRect().width,exact:el.classList.contains("ap-exact-key")};
  }));
  assert.deepEqual(await facts.locator(":scope>dd").allInnerTexts(),Object.values(data));
  assert.deepEqual(await p.evaluate(()=>actions),["shared","catalog"]);
  assert.ok(new Set(keys.map(k=>k.normalized)).size===keys.length&&keys.every(k=>k.width>0),JSON.stringify(keys));
});

for(const width of [320,1180])test("Pass184 passive report Unicode quotes distinguish exact keys without changing multilingual data at "+width,async t=>{
  const data={"xé":"Composed","xe\u0301":"Decomposed","\u200b":"Zero width space","\u200d":"Zero width joiner",
    plain:"Visible","plain\u200b":"Invisible suffix",'"x\\u00e9"':"Literal escape-looking key",
    "日本語":"Ordinary Japanese","café":"Ordinary accent",
    nested_details:{"café":1,"cafe\u0301":2,"\u{E0100}":3,normal_field:4}};
  const p=await mount(t,width,{summary:"Saved multilingual educational report",data},{inline:true});
  await p.locator(".ap-open").press("Enter");
  const facts=p.locator(".ap-result>.ap-values");await facts.waitFor();
  const dt=facts.locator(":scope>dt"),dd=facts.locator(":scope>dd");
  const expected=['"x\\u00e9"','"xe\\u0301"','"\\u200b"','"\\u200d"','"plain"','"plain\\u200b"',
    JSON.stringify('"x\\u00e9"'),"日本語","Café","Nested details"];
  assert.deepEqual(await dt.allTextContents(),expected);
  assert.deepEqual((await dd.allInnerTexts()).slice(0,9),Object.values(data).slice(0,9));
  const nested=dd.nth(9).locator(".ap-values");
  assert.deepEqual(await nested.locator(":scope>dt").allTextContents(),['"caf\\u00e9"','"cafe\\u0301"','"\\udb40\\udd00"',"Normal field"]);
  assert.deepEqual(await nested.locator(":scope>dd").allInnerTexts(),["1","2","3","4"]);
  assert.deepEqual(await dt.evaluateAll(items=>items.map(el=>el.classList.contains("ap-exact-key"))),[true,true,true,true,true,true,true,false,false,false]);
  await p.locator(".ap-json summary").press("Enter");
  assert.deepEqual(JSON.parse(await p.textContent(".ap-json pre")),data);
  assert.deepEqual(await p.evaluate(()=>actions),["shared","catalog"]);
  await check(p,"pass184-unicode-keys-"+width);
});

for(const width of [320,1180])test("Passive report invisible control facts preserve raw keys at "+width,async t=>{
  const data={plain:"Visible","plain\u0080":"Control suffix","\u0080":"First blank","\u009f":"Second blank",
    "A B":"Visible space","A\t\u0080B":"Collapsed space","word":"Visible text","wo\ufeffrd":"Invisible separator",ordinary_label:"Ordinary label","日本語":"Ordinary Japanese"};
  const p=await mount(t,width,{summary:"Saved report",data},{inline:true});
  await p.locator(".ap-open").press("Enter");
  const facts=p.locator(".ap-result>.ap-values");await facts.waitFor();
  const terms=facts.locator(":scope>dt");
  assert.deepEqual(await terms.allTextContents(),['"plain"','"plain\\u0080"','"\\u0080"','"\\u009f"',
    '"A\\u0020B"','"A\\t\\u0080B"','"word"','"wo\\ufeffrd"',"Ordinary label","日本語"]);
  assert.deepEqual(await facts.locator(":scope>dd").allInnerTexts(),Object.values(data));
  await p.locator(".ap-json summary").press("Enter");
  assert.deepEqual(JSON.parse(await p.textContent(".ap-json pre")),data);
  assert.deepEqual(await p.evaluate(()=>actions),["shared","catalog"]);
});

for(const width of [320,1180])test("Pass184 passive exact table names distinguish repeated ASCII spaces in accessibility at "+width,async t=>{
  const data={"A B":{columns:["Name","Count"],rows:[["First",1]]},
    "A  B":{columns:["Name","Count"],rows:[["Second",2]]},
    '"A\\u0020B"':"Literal escape-looking key", "ordinary label":"Ordinary label"};
  const p=await mount(t,width,{summary:"Saved comparison",data},{inline:true});
  await p.locator(".ap-open").press("Enter");
  const facts=p.locator(".ap-result>.ap-values");await facts.waitFor();
  const collapsed=await p.getByRole("table",{name:'"A B"',exact:true}).count();
  const snapshots=await Promise.all((await facts.locator("table").all()).map(table=>table.ariaSnapshot()));
  console.log(JSON.stringify({width,collapsed,snapshots}));
  assert.equal(collapsed,0,"A whitespace-collapsed accessibility name must not match either exact escaped table");
  const names=['"A\\u0020B"','"A\\u0020\\u0020B"'];
  for(const [i,name] of names.entries()){
    const table=p.getByRole("table",{name,exact:true});
    assert.equal(await table.count(),1);
    assert.equal(await p.getByRole("region",{name:name+" scroll area",exact:true}).count(),1);
    assert.deepEqual(await table.getByRole("cell").allTextContents(),i?["Second","2"]:["First","1"]);
  }
  assert.deepEqual(await facts.locator(":scope>dt").allTextContents(),[...names,JSON.stringify('"A\\u0020B"'),"Ordinary label"]);
  await p.locator(".ap-json summary").press("Enter");
  assert.deepEqual(JSON.parse(await p.textContent(".ap-json pre")),data);
  assert.deepEqual(await p.evaluate(()=>actions),["shared","catalog"]);
  await check(p,"pass184-ax-keys-"+width);
});

// Distinct saved summaries must not become indistinguishable disclosure names.
for(const width of [320,1180])for(const [kind,records] of [
  ["authored suffix",[["Design","a"],["Design","b"],["Design · a","c"]]],
  ["nested suffix",[["Design","a"],["Design","b"],["Design · a","c"],["Design · a · Result 3","d"]]],
  ["canonical titles",[["Café","a"],["Cafe\u0301","b"]]],
  ["Braille spacing",[["Build day","a"],["Build\u2800day","b"]]],
  ["repeated keys",[["Design","a"],["Design","a"]]],
  ["ordinary Unicode",[["👩‍💻 Guide","a"],["✈️ Travel","b"]]]
])test("agent1 Details disclosures have distinct accessible names "+kind+" at "+width,async t=>{
  const data={items:records.map(([title,key],i)=>({title,key,summary:"Fictional report "+i,source:"Synthetic reference "+i}))};
  const p=await mount(t,width,{summary:"Saved educational summaries",data},{inline:true});
  await p.locator(".ap-open").press("Enter");
  const articles=p.locator(".ap-articles"),details=articles.locator(".ap-info summary");
  await details.first().waitFor();
  assert.deepEqual(await articles.locator("h4").allTextContents(),records.map(([title])=>title));
  const labels=await details.evaluateAll(els=>els.map(el=>el.ariaLabel));
  assert.equal(labels.length,records.length);
  const session=await p.context().newCDPSession(p);
  const tree=await session.send("Accessibility.getFullAXTree");
  await session.detach();
  const names=tree.nodes.filter(n=>!n.ignored&&n.role?.value==="DisclosureTriangle"&&n.name?.value?.startsWith("Details · ")).map(n=>n.name.value);
  assert.deepEqual(names,labels);
  const key=name=>name.replace(/\p{Default_Ignorable_Code_Point}/gu,"").replace(/[\s\u2800]+/g," ").replace(/\p{Cc}/gu,"").normalize("NFC").trim().toLowerCase();
  assert.equal(new Set(names.map(key)).size,records.length,JSON.stringify(names));
  if(kind==="ordinary Unicode")assert.deepEqual(labels,records.map(([title])=>"Details · "+title));
  await p.locator(".ap-json summary").press("Enter");
  assert.deepEqual(JSON.parse(await p.textContent(".ap-json pre")),data);
  assert.deepEqual(await p.evaluate(()=>actions),["shared","catalog"]);
});

for(const width of [320,1180])for(const kind of ["cross-group","root-nested"])test("agent1 Details disclosures are distinct across result groups "+kind+" at "+width,async t=>{
  const record=(key)=>({title:"Design",key,summary:"Fictional summary",source:"Synthetic source "+key});
  const data=kind==="cross-group"?{first:[record("a")],second:[record("b")]}:
    {...record("root"),body:"Fictional detailed report.",related:[record("nested")]};
  const p=await mount(t,width,{summary:"Saved fictional report",data},{inline:true});
  await p.locator(".ap-open").press("Enter");
  const details=p.locator(".ap-result .ap-info summary");
  await details.first().waitFor();
  const labels=await details.evaluateAll(els=>els.map(el=>el.ariaLabel));
  assert.equal(labels.length,2);
  const session=await p.context().newCDPSession(p);
  const tree=await session.send("Accessibility.getFullAXTree");
  await session.detach();
  const names=tree.nodes.filter(n=>!n.ignored&&n.role?.value==="DisclosureTriangle"&&n.name?.value?.startsWith("Details · ")).map(n=>n.name.value);
  // CDP tree enumeration is not DOM order for a root/nested pair.
  assert.deepEqual([...names].sort(),[...labels].sort());
  assert.equal(new Set(names).size,2,JSON.stringify(names));
  assert.deepEqual(await p.locator(".ap-result h4").allTextContents(),["Design","Design"]);
  await p.locator(".ap-json summary").press("Enter");
  assert.deepEqual(JSON.parse(await p.textContent(".ap-json pre")),data);
  assert.deepEqual(await p.evaluate(()=>actions),["shared","catalog"]);
});

test("Unknown and mismatched table shapes stay ordinary exact data",async t=>{
  const data={wrongWidth:{columns:["A","B"],rows:[[1]]},
    duplicate:{columns:["A","A"],rows:[[1,2]]},
    extra:{columns:["A","B"],rows:[[1,2]],extra:true},
    nonscalar:{columns:["A","B"],rows:[[1,{x:2}]]}};
  const p=await mount(t,390,{summary:"Other data",data});
  assert.equal(await p.getByRole("table").count(),0);
  await p.locator(".ap-json summary").click();
  assert.deepEqual(JSON.parse(await p.textContent(".ap-json pre")),data);
});

for(const width of [320,390,1180])test("Native table keeps ordinary words readable and long text bounded at "+width,async t=>{
  const long="𝕏".repeat(260)+"unbroken".repeat(35),unicode="界".repeat(300);
  const data={comparison:{columns:["Assignment","Assignee","State"],rows:[
    ["Check release packaging","Leo Grey","submitted"],["Verify wallet upgrade","Leo Grey","working"]]},
    evidence:{columns:["Exact reference","Description","Status"],rows:[[long,unicode,"submitted"]]}};
  const p=await mount(t,width,{summary:"Current assignments",data});
  const comparison=p.getByRole("table",{name:"Comparison"}),evidence=p.getByRole("table",{name:"Evidence"});
  await evidence.waitFor();
  // A full ordinary word fits a readable column even when the whole table
  // needs horizontal scrolling. Range rectangles catch actual line breaks.
  const wraps=await comparison.locator("th,td").evaluateAll(cells=>cells.flatMap(cell=>{
    const split=[],walker=document.createTreeWalker(cell,NodeFilter.SHOW_TEXT);
    for(let text;(text=walker.nextNode());){
      for(const match of text.textContent.matchAll(/\S+/g)){
        const range=new Range();range.setStart(text,match.index);range.setEnd(text,match.index+match[0].length);
        if(new Set([...range.getClientRects()].map(r=>r.top)).size>1)split.push(match[0]);
      }
    }
    return split;
  }));
  assert.deepEqual(wraps,[]);
  assert.deepEqual(await evidence.getByRole("cell").allTextContents(),[long,unicode,"submitted"]);
  const limits=await evidence.locator("td").evaluateAll(cells=>cells.map(cell=>{
    const r=cell.getBoundingClientRect(),s=getComputedStyle(cell);
    return {width:r.width,cap:parseFloat(s.maxWidth)+parseFloat(s.paddingLeft)+parseFloat(s.paddingRight)+2,
      contained:cell.scrollWidth<=cell.clientWidth+1};
  }));
  assert.ok(limits.every(c=>c.width<=c.cap+1&&c.contained),JSON.stringify(limits));
  const region=p.getByRole("region",{name:"Evidence scroll area"});
  assert.ok(await region.evaluate(el=>el.scrollWidth<=1000&&el.getBoundingClientRect().right<=innerWidth));
  if(await region.evaluate(el=>el.scrollWidth>el.clientWidth+1)){
    await region.focus();await p.keyboard.press("ArrowRight");
    await p.waitForFunction(()=>document.activeElement.scrollLeft>0);
  }
  await check(p,"readable-table-"+width);
  await p.locator(".ap-json summary").click();
  assert.deepEqual(JSON.parse(await p.textContent(".ap-json pre")),data);
  assert.deepEqual(await p.evaluate(()=>actions),["tools","describe","call"]);
});

for(const [width,height,scale] of [
  [320,340,1],[568,320,1],[1180,340,1],[320,340,2],[390,340,2],[568,320,2],[1180,340,2],[320,220,2]
])test("Pass31 passive saved comparison · readable columns at "+width+"x"+height+" text="+scale,async t=>{
  const long="LongReferenceIdentifier".repeat(8),unicode="界".repeat(60);
  const data={comparison:{columns:["Documentation","Comprehension","Internationalization","Recommendations"],rows:[
    ["Accessible documentation","Independent observation","Yes","Improve introductory explanation"],
    ["Translation completeness","Comprehension assessment","No","Review terminology"],
    ["Pronunciation","Interoperability","Not measured","Recheck accessibility"]]},
    evidence:{columns:["Reference","Description","Status"],rows:[[long,unicode,"Completed"]]}};
  const p=await mount(t,width,{summary:"Saved evaluation",data},{height,inline:true});
  // Read the existing saved comparison, not a new operation.
  await p.locator(".ap-open").press("Enter");
  const table=p.getByRole("table",{name:"Comparison"}),evidence=p.getByRole("table",{name:"Evidence"});
  await table.waitFor();await evidence.waitFor();
  await p.locator(".ap-table-wrap").evaluateAll((els,scale)=>{
    const nodes=els.flatMap(el=>[el,...el.querySelectorAll("*")]),sizes=nodes.map(n=>parseFloat(getComputedStyle(n).fontSize));
    nodes.forEach((n,i)=>n.style.setProperty("font-size",sizes[i]*scale+"px","important"));
  },scale);
  const info=await p.locator(".ap-table table").evaluateAll(tables=>tables.map(el=>{
    const region=el.closest(".ap-table"),r=el.getBoundingClientRect(),b=region.getBoundingClientRect();
    return {width:r.width,regionWidth:b.width,regionLeft:b.left,regionRight:b.right,viewport:innerWidth,
      clipped:region.scrollWidth>region.clientWidth+1,root:document.documentElement.scrollWidth,
      cells:[...el.querySelectorAll("th,td")].map(cell=>{
        const r=cell.getBoundingClientRect(),walker=document.createTreeWalker(cell,NodeFilter.SHOW_TEXT),split=[];
        for(let n;(n=walker.nextNode());)for(const m of n.textContent.matchAll(/\S+/g)){
          const range=document.createRange();range.setStart(n,m.index);range.setEnd(n,m.index+m[0].length);
          if(new Set([...range.getClientRects()].map(r=>r.top)).size>1)split.push(m[0]);
        }
        return {text:cell.textContent,width:r.width,height:r.height,split,
          cap:parseFloat(getComputedStyle(cell).maxWidth),contained:cell.scrollWidth<=cell.clientWidth+1};
      })};
  }));
  if(process.env.STUDIO_PASS31_GEOMETRY)console.log("PASS31 TABLE "+JSON.stringify({width,height,scale,info}));
  assert.deepEqual(await table.getByRole("columnheader").allTextContents(),data.comparison.columns);
  assert.deepEqual(await table.getByRole("cell").allTextContents(),data.comparison.rows.flat());
  assert.deepEqual(await evidence.getByRole("cell").allTextContents(),[long,unicode,"Completed"]);
  assert.ok(info[0].clipped&&info.every(x=>x.root===x.viewport&&x.regionLeft>=0&&x.regionRight<=x.viewport),
    "True horizontal scrolling is contained to the comparison data");
  assert.ok(info[1].cells.every(c=>c.width<=c.cap+1&&c.contained),
    "Long technical identifiers remain bounded and complete: "+JSON.stringify(info[1].cells));
  assert.deepEqual(info[0].cells.flatMap(c=>c.split),[],
    "Ordinary educational words should never fragment in a horizontally scrollable table");
  const region=p.getByRole("region",{name:"Comparison scroll area"});
  const tip=p.getByText("Scroll sideways to see more columns.").first();await tip.waitFor();
  assert.equal(await region.getAttribute("aria-describedby"),await tip.getAttribute("id"));
  const first=table.locator("th").first(),last=table.locator("th").last();
  await region.focus();await first.scrollIntoViewIfNeeded();
  assert.ok(await region.evaluate(el=>el===document.activeElement&&el.scrollLeft===0));
  // Genuine ArrowRight scrolling in the focused, existing data region.
  await p.keyboard.press("ArrowRight");
  await p.waitForFunction(()=>document.activeElement.scrollLeft>0);
  for(let i=0;i<32;i++)await p.keyboard.press("ArrowRight");
  await p.waitForFunction(()=>{const el=document.activeElement;return el.scrollLeft+el.clientWidth>=el.scrollWidth;});
  // The native smooth gesture can reach the endpoint before scrollend.
  // Sample the actual boundary until it settles before reversing direction.
  const settleHorizontal=async()=>assert.ok(await region.evaluate(async el=>{
    let last=el.scrollLeft,stable=0;
    for(let i=0;i<90&&stable<4;i++){await new Promise(requestAnimationFrame);const x=el.scrollLeft;stable=x===last?stable+1:0;last=x;}
    return stable===4;
  }),"Native horizontal scroll settles");
  await settleHorizontal();
  const end=await region.evaluate(el=>el.scrollLeft);
  await last.scrollIntoViewIfNeeded(); // vertical reveal after horizontal end
  const reach=await last.evaluate(el=>{
    // Select the authored label's text range, not the wrapper and its
    // duplicate inline box. A real wrapped word still has multiple rects.
    const range=document.createRange();range.selectNodeContents(el.querySelector(":scope > .ap-label-text"));
    const r=range.getBoundingClientRect(),region=el.closest(".ap-table"),box=region.getBoundingClientRect();
    const parent=el.closest(".ap-scroll").getBoundingClientRect();
    return {left:region.scrollLeft,focused:document.activeElement===region,
      visible:range.getClientRects().length===1&&r.width>0&&r.height>0&&r.left>=Math.max(0,box.left,parent.left)&&r.right<=Math.min(innerWidth,box.right,parent.right)&&
        r.top>=Math.max(0,box.top,parent.top)&&r.bottom<=Math.min(innerHeight,box.bottom,parent.bottom)&&
        el.contains(document.elementFromPoint((r.left+r.right)/2,(r.top+r.bottom)/2))};
  });
  assert.ok(reach.focused&&reach.left===end,JSON.stringify({end,reach}));
  if(!reach.visible){
    // If the intact word is physically wider than the visible scrollport,
    // require every glyph to be fully readable across actual keyboard travel.
    const readable=()=>last.evaluate(el=>{
      const label=el.querySelector(":scope > .ap-label-text"),region=el.closest(".ap-table"),
        box=region.getBoundingClientRect(),parent=el.closest(".ap-scroll").getBoundingClientRect(),
        left=Math.max(0,box.left+region.clientLeft,parent.left),
        right=Math.min(innerWidth,box.left+region.clientLeft+region.clientWidth,parent.right),
        top=Math.max(0,box.top+region.clientTop,parent.top),
        bottom=Math.min(innerHeight,box.top+region.clientTop+region.clientHeight,parent.bottom);
      const range=document.createRange();range.selectNodeContents(label);const q=range.getBoundingClientRect();
      const visible=[],walker=document.createTreeWalker(label,NodeFilter.SHOW_TEXT);let total=0;
      for(let n;(n=walker.nextNode());){let offset=0;for(const ch of n.data){
        const glyph=document.createRange();glyph.setStart(n,offset);offset+=ch.length;glyph.setEnd(n,offset);
        if(!ch.trim())continue;
        const rects=[...glyph.getClientRects()];
        if(rects.length===1){const r=rects[0];if(r.width>0&&r.height>0&&r.left>=left&&r.right<=right&&r.top>=top&&r.bottom<=bottom&&el.contains(document.elementFromPoint((r.left+r.right)/2,(r.top+r.bottom)/2)))visible.push(total);}
        total++;
      }}
      return {focused:document.activeElement===region,offset:region.scrollLeft,total,visible,
        width:q.width,port:right-left,lines:range.getClientRects().length,vertical:q.height>0&&q.top>=top&&q.bottom<=bottom,
        rightReached:q.right<=right};
    });
    const rightFrame=await readable();
    assert.ok(rightFrame.focused&&rightFrame.offset===end&&rightFrame.width>rightFrame.port&&rightFrame.lines===1&&rightFrame.vertical&&rightFrame.rightReached&&rightFrame.visible.includes(rightFrame.total-1),JSON.stringify(rightFrame));
    await p.keyboard.press("ArrowLeft");
    await p.waitForFunction(end=>document.activeElement.scrollLeft<end,end);
    await settleHorizontal();
    const leftFrame=await readable();
    assert.ok(leftFrame.focused&&leftFrame.offset<end&&leftFrame.total===rightFrame.total&&leftFrame.lines===1&&leftFrame.vertical&&leftFrame.visible.includes(0),JSON.stringify(leftFrame));
    assert.deepEqual([...new Set([...rightFrame.visible,...leftFrame.visible])].sort((a,b)=>a-b),Array.from({length:rightFrame.total},(_,i)=>i),"Every intact header glyph is fully reachable with native horizontal keys");
    await p.keyboard.press("ArrowRight");
    await p.waitForFunction(end=>document.activeElement.scrollLeft===end,end);
    await settleHorizontal();
    assert.ok(await region.evaluate((el,end)=>el===document.activeElement&&el.scrollLeft===end,end));
    console.log("SAVED_TABLE_OVERSIZED_HEADER",JSON.stringify({width,height,scale,rightFrame,leftFrame}));
  }
  if(process.env.STUDIO_PASS31_CAPTURE&&scale===2)await p.screenshot({path:"/tmp/studio-pass31-table-fixed-"+width+"x"+height+"-text2.png"});
  await p.keyboard.press("ArrowLeft");
  await p.waitForFunction(end=>document.activeElement.scrollLeft<end,end);
  for(let i=0;i<31;i++)await p.keyboard.press("ArrowLeft");
  await p.waitForFunction(()=>document.activeElement.scrollLeft===0);
  await settleHorizontal();
  await first.scrollIntoViewIfNeeded();
  assert.ok(await region.evaluate(el=>document.activeElement===el&&el.scrollLeft===0));
  const json=p.locator(".ap-json summary");await json.press("Enter");
  assert.ok(await json.evaluate(el=>document.activeElement===el&&el.parentElement.open));
  assert.deepEqual(JSON.parse(await p.textContent(".ap-json pre")),data);
  await check(p,"pass31-saved-comparison-"+width+"-"+height+"-"+scale);
  assert.deepEqual(await p.evaluate(()=>actions),["shared","catalog"]);
});

const snapshotDateCases=[
  ...[320,568,1180].flatMap(width=>[1,2].flatMap(scale=>["en-US","de-DE","ja-JP"].map(locale=>[width,340,scale,locale]))),
  [320,220,2,"de-DE"],[320,220,2,"ja-JP"]
];
for(const [width,height,scale,locale] of snapshotDateCases)test("Pass33 passive snapshot · localized date remains readable at "+width+"x"+height+" text="+scale+" "+locale,async t=>{
 const updated=1800000000,data={note:"Example reading evidence."};
 const p=await mount(t,width,{summary:"Saved reading observation.",data,updated},{height,inline:true,locale});
 const footer=p.locator(".ap-card>.ap-foot"),date=footer.locator("small"),open=footer.locator(".ap-open");
 await footer.evaluate((el,scale)=>{
   const nodes=[el,...el.querySelectorAll("*")],sizes=nodes.map(n=>parseFloat(getComputedStyle(n).fontSize));
   nodes.forEach((n,i)=>n.style.setProperty("font-size",sizes[i]*scale+"px","important"));
 },scale);
 const expected=await p.evaluate(updated=>new Date(updated*1000).toLocaleString(undefined,{dateStyle:"medium",timeStyle:"short"}),updated);
 assert.equal(await date.innerText(),expected,"Preserve the browser's exact localized saved date");
 const layout=await footer.evaluate(el=>{
   const rect=e=>{const r=e.getBoundingClientRect();return {x:r.x,y:r.y,w:r.width,h:r.height};};
   const date=el.querySelector("small"),open=el.querySelector(".ap-open"),tokens=[];
   for(const match of date.firstChild.textContent.matchAll(/\S+/g)){
     const r=document.createRange();r.setStart(date.firstChild,match.index);r.setEnd(date.firstChild,match.index+match[0].length);
     tokens.push({token:match[0],boxes:[...r.getClientRects()].map(b=>({x:b.x,w:b.width,y:b.y,h:b.height}))});
   }
   return {footer:rect(el),date:rect(date),open:rect(open),text:date.textContent,tokens,root:document.documentElement.scrollWidth};
 });
 if(process.env.STUDIO_PASS33_GEOMETRY)console.log("PASS33 SNAPSHOT "+JSON.stringify({width,height,scale,locale,layout}));
 await footer.scrollIntoViewIfNeeded();
 if(process.env.STUDIO_PASS33_CAPTURE&&width===320&&scale===2)await p.screenshot({path:"/tmp/studio-pass33-date-"+locale+"-"+width+"x"+height+"-fixed.png"});
 assert.deepEqual(layout.tokens.filter(t=>t.boxes.length!==1),[],"An ordinary localized date or time token must not split");
 assert.equal(layout.root,width,"No page horizontal overflow");
 assert.ok(await date.evaluate(el=>{
   const r=document.createRange();r.selectNodeContents(el);
   const lines=[...r.getClientRects()];
   return lines.length>0&&lines.every(b=>b.left>=0&&b.right<=innerWidth&&b.top>=0&&b.bottom<=innerHeight&&
     el.contains(document.elementFromPoint((b.left+b.right)/2,(b.top+b.bottom)/2)));
 }),"The actual localized saved date must be readable in the viewport");
 // The existing Open control remains reachable by native keyboard focus.
 // Don't activate it: this scope uses no record reads or operations.
 await p.keyboard.press("Tab");
 assert.ok(await open.evaluate(el=>{
   const r=el.getBoundingClientRect(),range=document.createRange();range.selectNodeContents(el);
   const text=range.getBoundingClientRect(),visibleHeight=Math.min(r.bottom,innerHeight)-Math.max(r.top,0);
   return document.activeElement===el&&r.left>=0&&r.right<=innerWidth&&visibleHeight>=44&&
     text.left>=0&&text.right<=innerWidth&&text.top>=0&&text.bottom<=innerHeight&&range.getClientRects().length===1&&
     el.contains(document.elementFromPoint((r.left+r.right)/2,(r.top+r.bottom)/2));
 }),"The existing Open control remains intact and keyboard reachable");
 await check(p,"pass33-passive-snapshot-"+width+"-"+height+"-"+scale+"-"+locale);
 assert.deepEqual(await p.evaluate(()=>actions),[]);
});

for(const [width,height,scale] of [
  [320,340,1],[390,340,1],[568,320,1],[1180,340,1],
  [320,340,2],[390,340,2],[568,320,2],[1180,340,2],[320,220,2],[568,240,2]
])test("Pass30 passive saved graph · readable exact scale labels at "+width+"x"+height+" text="+scale,async t=>{
  const data={
    observations:[100000.25,120000.5,101000.75,99000.25,110000.5],
    comparisons:[-12500.25,-12000.5,-13500.75,-11500.25],
    constant:[12.345,12.345,12.345,12.345],
    extreme:[-Number.MAX_VALUE,0,Number.MAX_VALUE,0]
  };
  const p=await mount(t,width,{summary:"Saved measurements",data},{height,inline:true});
  // A keyboard-opened saved receipt is a read, not an operation invocation.
  const open=p.locator(".ap-open");await open.press("Enter");
  const series=p.locator(".ap-series");await series.first().waitFor();
  assert.equal(await series.count(),Object.keys(data).length);
  await series.evaluateAll((els,scale)=>{
    const nodes=els.flatMap(el=>[el,...el.querySelectorAll("*")]);
    const sizes=nodes.map(n=>parseFloat(getComputedStyle(n).fontSize));
    nodes.forEach((n,i)=>n.style.setProperty("font-size",sizes[i]*scale+"px","important"));
  },scale);
  const info=await series.evaluateAll(els=>els.map(el=>{
    const rect=e=>{const r=e.getBoundingClientRect();return {x:r.x,y:r.y,w:r.width,h:r.height};};
    const lines=e=>{const r=document.createRange();r.selectNodeContents(e);return [...r.getClientRects()].map(x=>({x:x.x,y:x.y,w:x.width,h:x.height}));};
    const plot=el.querySelector(".ap-plot"),range=el.querySelector(".ap-range"),svg=el.querySelector("svg");
    return {series:rect(el),plot:rect(plot),range:rect(range),svg:rect(svg),
      root:document.documentElement.scrollWidth,width:innerWidth,labels:[...range.children].map(e=>({text:e.textContent,rect:rect(e),lines:lines(e)})),
      values:[...el.querySelectorAll("li")].map(e=>({text:e.textContent,rect:rect(e),lines:lines(e)}))};
  }));
  if(process.env.STUDIO_PASS30_GEOMETRY)console.log("PASS30 PLOT "+JSON.stringify({width,height,scale,info}));
  for(const [i,values] of Object.values(data).entries()){
    const graph=series.nth(i),shape=info[i];
    const plot=graph.locator(".ap-plot");
    assert.equal(await plot.getAttribute("aria-hidden"),"true");
    const endpoints=[String(Math.max(...values))];
    if(Math.min(...values)!==Math.max(...values))endpoints.push(String(Math.min(...values)));
    assert.deepEqual(shape.labels.map(label=>label.text),endpoints,"Exact signed axis values");
    assert.deepEqual(await graph.getByRole("list",{name:values.length+" values in order"}).getByRole("listitem").allTextContents(),values.map(String));
    assert.equal(shape.root,shape.width,"No document horizontal overflow");
    assert.ok(shape.svg.w>=shape.plot.w/2-8,"Reserve at least half the plot width less its gap for the chart: "+JSON.stringify(shape));
    assert.ok(await plot.locator("polyline").evaluate(el=>[...el.points].every(p=>Number.isFinite(p.x)&&Number.isFinite(p.y))));
    assert.ok(shape.labels.every(label=>label.lines.every(line=>line.x>=shape.plot.x-.5&&line.x+line.w<=shape.plot.x+shape.plot.w+.5)));
    if(i===3)continue; // Extremely long exact number representations may wrap.
    assert.ok(shape.labels.every(label=>label.lines.length===1),
      "Each ordinary signed number must be visually intact at its graph boundary: "+JSON.stringify(shape.labels));
    assert.ok(shape.values.every(value=>value.lines.length===1),"Ordinary ordered values must remain visually intact");
    for(const label of await graph.locator(".ap-range span").all()){
      await label.scrollIntoViewIfNeeded();
      assert.ok(await label.evaluate(el=>{
        const range=document.createRange();range.selectNodeContents(el);
        const r=range.getBoundingClientRect();
        const scroll=el.closest(".ap-scroll").getBoundingClientRect();
        return r.width>0&&r.height>0&&r.left>=Math.max(0,scroll.left)&&r.right<=Math.min(innerWidth,scroll.right)&&
          r.top>=Math.max(0,scroll.top)&&r.bottom<=Math.min(innerHeight,scroll.bottom)&&
          el.contains(document.elementFromPoint((r.left+r.right)/2,(r.top+r.bottom)/2));
      }),"The actual endpoint text is visibly reachable inside the scroller");
    }
  }
  if(process.env.STUDIO_PASS30_CAPTURE&&scale===2){
    await series.first().locator(".ap-plot").scrollIntoViewIfNeeded();
    await p.screenshot({path:"/tmp/studio-pass30-plot-fixed-"+width+"x"+height+"-text2.png"});
  }
  const json=p.locator(".ap-json summary");await json.press("Enter");
  assert.ok(await json.evaluate(el=>document.activeElement===el&&el.parentElement.open));
  assert.deepEqual(JSON.parse(await p.textContent(".ap-json pre")),data);
  await check(p,"pass30-saved-graph-"+width+"-"+height+"-"+scale);
  assert.deepEqual(await p.evaluate(()=>actions),["shared","catalog"]);
});

for(const width of [320,1180])for(const mode of ["siblings","exact keys"])test("Independent P62 passive nested table labels · "+mode+" at "+width,async t=>{
  const table=v=>({columns:["Observation","Count"],rows:[[v,1],[v+" follow-up",2]]});
  const data=mode==="siblings"?{report:{baseline_comparison:table("Baseline"),current_comparison:table("Current")}}:
    {report:{"café":table("Baseline"),"cafe\u0301":table("Current")}};
  const expected=mode==="siblings"?["Baseline comparison","Current comparison"]:
    ['"caf\\u00e9"','"cafe\\u0301"'];
  const p=await mount(t,width,{summary:"Saved educational comparisons",data},{inline:true});
  await p.locator(".ap-open").press("Enter");const tables=p.locator(".ap-result table");await tables.first().waitFor();
  assert.equal(await tables.count(),2);
  const observed=await tables.evaluateAll(els=>els.map(el=>({name:el.ariaLabel,region:el.parentElement.ariaLabel,cells:[...el.querySelectorAll("td")].map(td=>td.textContent)})));
  console.log("NESTED_TABLE_ACCESSIBLE_LABELS",JSON.stringify({width,mode,observed,genericAX:await p.getByRole("table",{name:"Data table",exact:true}).count()}));
  assert.deepEqual(observed.map(t=>t.cells),[["Baseline","1","Baseline follow-up","2"],["Current","1","Current follow-up","2"]]);
  assert.deepEqual(observed.map(t=>t.name),expected);
  const ax=await p.context().newCDPSession(p);const tree=await ax.send("Accessibility.getFullAXTree");await ax.detach();
  const names=role=>tree.nodes.filter(n=>!n.ignored&&n.role?.value===role).map(n=>n.name?.value);
  assert.deepEqual(names("table").sort(),[...expected].sort());
  assert.deepEqual(names("region").filter(n=>n?.endsWith(" scroll area")).sort(),expected.map(n=>n+" scroll area").sort());
  for(const [i,name] of expected.entries()){
    assert.equal(await p.getByRole("table",{name,exact:true}).count(),1);
    const region=p.getByRole("region",{name:name+" scroll area",exact:true});assert.equal(await region.count(),1);
    await region.focus();await region.scrollIntoViewIfNeeded();assert.ok(await region.evaluate(e=>e===document.activeElement));
    assert.equal(await region.getByRole("cell").first().textContent(),i?"Current":"Baseline");
  }
  await check(p,"p62-nested-table-visible-"+width+"-"+mode.replaceAll(" ","-"));
  await p.locator(".ap-json summary").press("Enter");assert.deepEqual(JSON.parse(await p.textContent(".ap-json pre")),data);
  await check(p,"p62-nested-table-"+width+"-"+mode.replaceAll(" ","-"));assert.deepEqual(await p.evaluate(()=>actions),["shared","catalog"]);
});

for(const width of [320,1180])for(const kind of ["branches","array","reserved context","canonical branches","root array"])test("Repeated saved table names remain discoverable · "+kind+" at "+width,async t=>{
  const table=v=>({columns:["Observation","Count"],rows:[[v,1]]});
  const first=table("Baseline"),second=table("Current"),third=table("Literal context"),fourth=table("Literal suffix");
  const branch={baseline:{comparison:first},current:{comparison:second}};
  const {data,expected,cells}={
    branches:{data:{report:branch},expected:["Comparison · Report · Baseline","Comparison · Report · Current"],cells:["Baseline","Current"]},
    array:{data:{report:{comparisons:[first,second]}},expected:["Data table · Report · Comparisons","Data table · Report · Comparisons · Result 2"],cells:["Baseline","Current"]},
    "reserved context":{data:{report:branch,"Comparison · Report · Baseline":third,"Comparison · Report · Baseline · Result 1":fourth},
      expected:["Comparison · Report · Baseline · Result 1 (2)","Comparison · Report · Current","Comparison · Report · Baseline","Comparison · Report · Baseline · Result 1"],cells:["Baseline","Current","Literal context","Literal suffix"]},
    "canonical branches":{data:{report:{baseline:{"café":first},current:{"cafe\u0301":second}}},expected:["Café · Report · Baseline","Cafe\u0301 · Report · Current"],cells:["Baseline","Current"]},
    "root array":{data:[first,second],expected:["Data table · Result 1","Data table · Result 2"],cells:["Baseline","Current"]}
  }[kind];
  const p=await mount(t,width,{summary:"Saved repeated comparisons",data},{inline:true});
  await p.locator(".ap-open").press("Enter");const tables=p.locator(".ap-result table");await tables.first().waitFor();
  const observed=await tables.evaluateAll(els=>els.map(el=>({name:el.ariaLabel,region:el.parentElement.ariaLabel,cells:[...el.querySelectorAll("td")].map(td=>td.textContent)})));
  console.log("REPEATED_TABLE_ACCESSIBLE_LABELS",JSON.stringify({width,kind,observed}));
  assert.deepEqual(observed.map(t=>t.cells),cells.map(v=>[v,"1"]));
  assert.deepEqual(observed.map(t=>t.name),expected);
  assert.deepEqual(observed.map(t=>t.region),expected.map(n=>n+" scroll area"));
  const ax=await p.context().newCDPSession(p);const tree=await ax.send("Accessibility.getFullAXTree");await ax.detach();
  const names=role=>tree.nodes.filter(n=>!n.ignored&&n.role?.value===role).map(n=>n.name?.value);
  assert.deepEqual(names("table").sort(),[...expected].sort());
  assert.deepEqual(names("region").filter(n=>n?.endsWith(" scroll area")).sort(),expected.map(n=>n+" scroll area").sort());
  for(const [i,name] of expected.entries()){
    assert.equal(await p.getByRole("table",{name,exact:true}).count(),1);
    const region=p.getByRole("region",{name:name+" scroll area",exact:true});assert.equal(await region.count(),1);
    if(i)await p.keyboard.press("Tab");else await region.focus();
    assert.ok(await region.evaluate(e=>e===document.activeElement),"Keyboard follows the exact ordered table regions");
    await region.scrollIntoViewIfNeeded();
    assert.equal(await region.getByRole("cell").first().textContent(),cells[i]);
  }
  await check(p,"p62-repeated-table-visible-"+width+"-"+kind.replaceAll(" ","-"));
  await p.locator(".ap-json summary").press("Enter");assert.deepEqual(JSON.parse(await p.textContent(".ap-json pre")),data);
  await check(p,"p62-repeated-table-"+width+"-"+kind.replaceAll(" ","-"));assert.deepEqual(await p.evaluate(()=>actions),["shared","catalog"]);
});

for(const width of [320,1180])for(const kind of ["spacing","canonical","invisible","literal exact name","ordinary","identical raw"])test("Saved table column identities remain readable · "+kind+" at "+width,async t=>{
  const variants={
    spacing:{columns:["Score 1","Score  1","count_per_test","日本語"],expected:['"Score\\u00201"','"Score\\u0020\\u00201"',"count_per_test","日本語"]},
    canonical:{columns:["café","cafe\u0301","Status"],expected:['"caf\\u00e9"','"cafe\\u0301"',"Status"]},
    invisible:{columns:["\u200b","\u0080","Observation"],expected:['"\\u200b"','"\\u0080"',"Observation"]},
    "literal exact name":{columns:["A B","A  B",'"A\\u0020B"',"count_per_test"],expected:['"A\\u0020B"','"A\\u0020\\u0020B"','"\\"A\\\\u0020B\\""',"count_per_test"]},
    ordinary:{columns:["metric_label","Status","Εκτίμηση","得分"],expected:["metric_label","Status","Εκτίμηση","得分"]},
    "identical raw":{columns:["Score","Score"],expected:null}
  };
  const {columns,expected}=variants[kind],rows=[columns.map((_,i)=>i+1),columns.map((_,i)=>"Value "+(i+1))];
  const data={comparison:{columns,rows}},p=await mount(t,width,{summary:"Saved classroom comparison",data},{inline:true});
  await p.locator(".ap-open").press("Enter");await p.locator(".ap-answer").waitFor();
  const table=p.getByRole("table",{name:"Comparison",exact:true});
  if(expected){
    await table.waitFor();
    const headers=table.getByRole("columnheader"),text=await headers.allTextContents();
    let names;
    if(process.env.ENGINE==="webkit"){
      assert.equal(await headers.count(),expected.length);
      names=[];
      for(const name of expected){const header=table.getByRole("columnheader",{name,exact:true});assert.equal(await header.count(),1);names.push(name);}
      console.log("SAVED_TABLE_NATIVE_ROLE_SNAPSHOT",await table.ariaSnapshot());
    }else{
      const ax=await p.context().newCDPSession(p);const tree=await ax.send("Accessibility.getFullAXTree");await ax.detach();
      names=tree.nodes.filter(n=>!n.ignored&&n.role?.value==="columnheader").map(n=>n.name?.value);
    }
    console.log("SAVED_TABLE_COLUMN_IDENTITY",JSON.stringify({width,kind,text,names}));
    assert.deepEqual(await table.getByRole("cell").allTextContents(),rows.flat().map(String));
    assert.deepEqual(text,expected);assert.deepEqual(names.sort(),[...expected].sort());
    for(const name of expected)assert.equal(await table.getByRole("columnheader",{name,exact:true}).count(),1);
    assert.ok(await headers.evaluateAll(els=>els.every(el=>{
      const range=document.createRange();range.selectNodeContents(el);
      return el.scope==="col"&&[...range.getClientRects()].some(r=>r.width>0&&r.height>0);
    })),"Every exact column identity has a visible label");
    const region=p.getByRole("region",{name:"Comparison scroll area",exact:true});await region.focus();
    assert.ok(await region.evaluate(el=>el===document.activeElement));
    await check(p,"pass65-table-columns-"+width+"-"+kind.replaceAll(" ","-"));
    await p.keyboard.press("Tab");assert.ok(await p.locator(".ap-json summary").evaluate(el=>el===document.activeElement));
  }else {assert.equal(await table.count(),0);await p.locator(".ap-json summary").focus();}
  await p.keyboard.press("Enter");assert.deepEqual(JSON.parse(await p.textContent(".ap-json pre")),data);
  assert.deepEqual(await p.evaluate(()=>actions),["shared","catalog"]);
  await check(p,"pass65-table-columns-json-"+width+"-"+kind.replaceAll(" ","-"));
});

for(const width of [320,1180])for(const full of [false,true])for(const [kind,title] of [["ignorable","\u200B\u2060\u0007"],["braille blank","\u2800"],["mixed blank","\u2800 \u200B\u2800"]])test("Saved record headings · exact invisible title "+kind+" "+width+" full="+full,async t=>{
 const visible="A\u200DB observation",item={title,summary:"Original summary.",body:"Original body.",key:"example:1"};
 const data=full?item:{items:[item,{...item,title:visible,key:"example:2"}]};
 const p=await mount(t,width,{summary:"Saved observation",data},{inline:true});
 await p.locator(".ap-open").click();await p.locator(".ap-json summary").waitFor();
 assert.equal(await p.locator(".ap-articles,.ap-article,.ap-result h4").count(),0);
 assert.ok(await p.locator(".ap-values dt").filter({hasText:/^Title$/}).count()>=1);
 assert.ok(await p.locator(".ap-values dt").filter({hasText:/^Summary$/}).count()>=1);
 assert.equal(await p.locator(".ap-values dd").filter({hasText:/^Original summary\.$/}).count(),full?1:2);
 await p.locator(".ap-json summary").click();assert.deepEqual(JSON.parse(await p.textContent(".ap-json pre")),data);
 assert.equal(await p.evaluate(()=>actions.includes("call")),false);
});
for(const width of [320,1180])for(const full of [false,true])for(const [kind,title] of [["joined","A\u200DB observation"],["braille dot","\u2801"],["mixed visible","\u2800\u2801 A\u200DB"]])test("Saved record headings · visible authored title stays exact "+kind+" "+width+" full="+full,async t=>{
 const item={title,summary:"Original summary.",body:"Original body.",key:"example:1"};
 const data=full?item:{items:[item]};
 const p=await mount(t,width,{summary:"Saved observation",data},{inline:true});
 await p.locator(".ap-open").click();await p.locator(".ap-result h4").waitFor();
 assert.deepEqual(await p.locator(".ap-result h4").allTextContents(),[title]);
 await p.locator(".ap-json summary").click();assert.deepEqual(JSON.parse(await p.textContent(".ap-json pre")),data);
 assert.equal(await p.evaluate(()=>actions.includes("call")),false);
});

for(const width of [320,1180])for(const kind of ["blank","collision"])for(const shape of ["fields","columns"])test("Saved Braille labels · "+[kind,shape,width].join(" "),async t=>{
 const keys=kind==="blank"?["\u2800","\u2800\u2800","\u2801","A\u2800B"]:["A\u2800B","A B",'"\\u2800"',"\u2800","\u2801"];
 const expected=kind==="blank"?['"\\u2800"','"\\u2800\\u2800"',"\u2801","A\u2800B"]:
   ['"A\\u2800B"','"A\\u0020B"','"\\\"\\\\u2800\\\""','"\\u2800"',"\u2801"];
 const values=keys.map((_,i)=>i+1),data=shape==="fields"?Object.fromEntries(keys.map((k,i)=>[k,values[i]])):{columns:keys,rows:[values]};
 const page=await mount(t,width,{summary:"Saved classroom records",data},{inline:true});
 await page.locator(".ap-open").press("Enter");await page.locator(".ap-json summary").waitFor();
 const labels=page.locator(shape==="fields"?".ap-result>.ap-values>dt":".ap-result th"),cells=page.locator(shape==="fields"?".ap-result>.ap-values>dd":".ap-result td");
 assert.deepEqual(await labels.allTextContents(),expected);
 assert.deepEqual(await cells.allTextContents(),values.map(String));
 assert.ok(await labels.evaluateAll(els=>els.every(el=>{const r=document.createRange();r.selectNodeContents(el);return [...r.getClientRects()].some(b=>b.width>0&&b.height>0);})));
 await page.locator(".ap-json summary").press("Enter");assert.deepEqual(JSON.parse(await page.textContent(".ap-json pre")),data);
 assert.deepEqual(await page.evaluate(()=>actions),["shared","catalog"]);
});

for(const width of [320,1180])for(const [dir,rtl,value] of [["rtl",false,"Result 5!"],["ltr",true,"مرحبا 12.5!"],["ltr",true,"שלום 10.2!"]])for(const shape of ["facts","list","table"])
 test("Factual scalar punctuation direction "+[width,dir,value,shape].join(" "),async t=>{
  const data=shape==="facts"?{observation:value,nested:{count:5}}:shape==="list"?[value,"neutral"]:{columns:["Finding","Count"],rows:[[value,5]]},p=await mount(t,width,{summary:"Fictional measurements",data});
  await p.evaluate(dir=>document.documentElement.dir=dir,dir);
  const field=p.locator(shape==="facts"?".ap-result>.ap-values>dd":shape==="list"?".ap-result>.ap-items>li":".ap-result tbody td").first();await field.scrollIntoViewIfNeeded();
  const geometry=await field.evaluate(el=>{const text=el.querySelector(":scope > .ap-item-text")||el,n=text.firstChild,rx=i=>{const r=new Range();r.setStart(n,i);r.setEnd(n,i+1);const a=r.getBoundingClientRect();return {x:a.x,width:a.width,top:a.top,height:a.height,hit:el.contains(document.elementFromPoint(a.x+a.width/2,a.y+a.height/2))}};return {value:el.textContent,first:rx(0),last:rx(n.length-1),bidi:getComputedStyle(text).unicodeBidi,align:getComputedStyle(el).textAlign,dir:getComputedStyle(el.closest("tr")||el).direction,textDir:getComputedStyle(text).direction}});
  assert.equal(geometry.value,value);assert.equal(geometry.dir,dir);
  if(shape==="table")assert.equal(geometry.textDir,rtl?"rtl":"ltr");
  assert.equal(geometry.align,shape==="table"&&dir==="rtl"?"right":"left");
  assert.ok(geometry.first.width>0&&geometry.last.width>0&&geometry.first.height>0&&geometry.last.height>0&&geometry.first.hit&&geometry.last.hit&&Math.abs(geometry.first.top-geometry.last.top)<1,JSON.stringify(geometry));
  assert.ok(rtl?geometry.last.x<geometry.first.x:geometry.last.x>geometry.first.x,JSON.stringify(geometry));
  if(shape==="facts"){const nested=p.locator(".ap-result>.ap-values>dd").nth(1);assert.notEqual(await nested.evaluate(el=>getComputedStyle(el).unicodeBidi),"plaintext");}
  await p.locator(".ap-json summary").click();assert.deepEqual(JSON.parse(await p.textContent(".ap-json pre")),data);
 });

for(const [dir,rtl,value] of [["rtl",false,"Result 5!"],["ltr",true,"مرحبا 12.5!"],["ltr",true,"שלום 10.2!"]])for(const shape of ["facts","list","table"])
test("Scalar result physical alignment · "+[dir,value,shape].join(" "),async t=>{
 const width=1180,data=shape==="facts"?{observation:value,nested:{count:5}}:shape==="list"?[value,"neutral"]:{columns:["Finding","Count"],rows:[[value,5],["Longer comparison measurement in a separate row",6]]};
 const p=await mount(t,width,{summary:"Fictional measurements",data});await p.evaluate(dir=>document.documentElement.dir=dir,dir);
 const field=p.locator(shape==="facts"?".ap-result>.ap-values>dd":shape==="list"?".ap-result>.ap-items>li":".ap-result tbody td").first();
 await field.scrollIntoViewIfNeeded();
 const observed=await field.evaluate(el=>{
  const text=el.querySelector(":scope > .ap-item-text")||el,n=text.firstChild;
  function read(){const b=el.getBoundingClientRect(),style=getComputedStyle(el),glyphs=[];
   for(let i=0;i<n.length;i++){if(/\s/u.test(n.data[i]))continue;const q=new Range();q.setStart(n,i);q.setEnd(n,i+1);const rs=[...q.getClientRects()].filter(r=>r.width>0&&r.height>0);if(rs.length!==1)throw Error("Missing glyph");glyphs.push(rs[0]);}
   const first=glyphs[0],last=glyphs.at(-1),left=Math.min(...glyphs.map(r=>r.left))-b.left-parseFloat(style.paddingLeft)-parseFloat(style.borderLeftWidth),right=b.right-parseFloat(style.paddingRight)-parseFloat(style.borderRightWidth)-Math.max(...glyphs.map(r=>r.right));
   return {left,right,align:style.textAlign,bidi:getComputedStyle(text).unicodeBidi,first:first.left,last:last.left,one:glyphs.every(g=>Math.abs(g.top-first.top)<1),hit:glyphs.every(g=>el.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2)))};
  }
  const actual=read(),previous=text.getAttribute("dir");text.removeAttribute("dir");text.style.unicodeBidi="normal";const old=read();if(previous!==null)text.dir=previous;text.style.removeProperty("unicode-bidi");return {actual,old,restored:read()};
 });
 console.log("SCALAR_HOST_ALIGNMENT",JSON.stringify({shape,dir,value,observed}));
 assert.ok(observed.actual.one&&observed.actual.hit&&observed.old.one&&observed.old.hit,JSON.stringify(observed));
 assert.ok(rtl?observed.actual.last<observed.actual.first:observed.actual.last>observed.actual.first,JSON.stringify(observed));
 assert.ok(["left","right","first","last"].every(k=>Math.abs(observed.restored[k]-observed.actual[k])<=.05)&&["align","bidi","one","hit"].every(k=>observed.restored[k]===observed.actual[k]),JSON.stringify(observed));
 const edge=shape==="table"&&dir==="rtl"?"right":"left";
 assert.ok(Math.abs(observed.old[edge])<=1&&Math.abs(observed.actual[edge]-observed.old[edge])<=1,JSON.stringify({edge,observed}));
 await p.locator(".ap-json summary").click();assert.deepEqual(JSON.parse(await p.textContent(".ap-json pre")),data);
});

for(const shape of ["facts","list","table"])test("Scalar result exact signed and opaque display · "+shape,async t=>{
 const values=[-42.5,"-42.50","SYS-42.50/v2","/synthetic/path/a-7","123-45"];
 const data=shape==="facts"?Object.fromEntries(values.map((v,i)=>["value"+i,v])):shape==="list"?values:{columns:["Value","Count"],rows:values.map(v=>[v,1])};
 const p=await mount(t,1180,{summary:"Fictional signed values",data});
 await p.evaluate(()=>document.documentElement.dir="rtl");
 const fields=p.locator(shape==="facts"?".ap-result>.ap-values>dd":shape==="list"?".ap-result>.ap-items>li":".ap-result tbody td:first-child");
 assert.equal(await fields.count(),values.length);
 for(let i=0;i<values.length;i++){
  const field=fields.nth(i);await field.scrollIntoViewIfNeeded();
  const observed=await field.evaluate(el=>{
   const text=el.querySelector(":scope > .ap-item-text")||el,n=text.firstChild;
   function order(){const glyphs=[];for(let i=0;i<n.length;i++){const q=new Range();q.setStart(n,i);q.setEnd(n,i+1);const rs=[...q.getClientRects()].filter(r=>r.width>0&&r.height>0);if(rs.length!==1)throw Error("Missing glyph");glyphs.push({i,x:rs[0].x,y:rs[0].y});}
    if(!glyphs.every(g=>Math.abs(g.y-glyphs[0].y)<1))throw Error("Unexpected wrap");
    return glyphs.sort((a,b)=>a.x-b.x).map(g=>n.data[g.i]).join("");
   }
   const actual=order(),previous=text.getAttribute("dir");text.removeAttribute("dir");text.style.unicodeBidi="normal";const old=order();text.dir="ltr";text.style.unicodeBidi="isolate";const reference=order();
   if(previous===null)text.removeAttribute("dir");else text.dir=previous;
   text.style.removeProperty("unicode-bidi");
   return {text:n.data,actual,old,reference,restored:order()};
  });
  console.log("SCALAR_SIGNED_OPAQUE",JSON.stringify({shape,value:values[i],observed}));
  assert.equal(observed.text,String(values[i]));assert.equal(observed.actual,String(values[i]));assert.equal(observed.actual,observed.reference);assert.equal(observed.restored,observed.actual);
 }
 await p.locator(".ap-json summary").click();assert.deepEqual(JSON.parse(await p.textContent(".ap-json pre")),data);
});

for(const [dir,rtl,value] of [["rtl",false,"The recorded measurement contains an explicitly authored longer explanation 123.5!"],["ltr",true,"دليل تعليمي يشرح الملاحظات ومقارنة النتائج ومناقشة القراءات المسجلة 12.5!"],["ltr",true,"מדריך לימודי מסביר תצפיות והשוואת תוצאות וקריאה מדויקת 10.2!"]])
test("Scalar table wrapped physical line alignment · "+dir+" "+value,async t=>{
 const data={columns:["Finding","Count"],rows:[[value,5]]},p=await mount(t,320,{summary:"Fictional observations",data});
 await p.evaluate(dir=>document.documentElement.dir=dir,dir);
 const field=p.locator(".ap-result tbody td").first();await field.scrollIntoViewIfNeeded();
 const observed=await field.evaluate((el,rtl)=>{
  const n=el.firstChild;
  function geometry(){
   const r=el.getBoundingClientRect(),s=getComputedStyle(el),left=r.left+parseFloat(s.paddingLeft)+parseFloat(s.borderLeftWidth),right=r.right-parseFloat(s.paddingRight)-parseFloat(s.borderRightWidth),chars=[],bands=[];
   for(let i=0;i<n.length;i++){if(/\s/u.test(n.data[i]))continue;const q=new Range();q.setStart(n,i);q.setEnd(n,i+1);const rs=[...q.getClientRects()].filter(b=>b.width>0&&b.height>0);if(rs.length!==1)throw Error("Missing visible glyph");const b=rs[0];chars.push(b);let band=bands.find(l=>Math.min(l.bottom,b.bottom)-Math.max(l.top,b.top)>.5*Math.min(l.bottom-l.top,b.height));if(band){band.left=Math.min(band.left,b.left);band.right=Math.max(band.right,b.right);band.top=Math.min(band.top,b.top);band.bottom=Math.max(band.bottom,b.bottom);}else bands.push({left:b.left,right:b.right,top:b.top,bottom:b.bottom});}
   const last=chars.at(-1),peers=chars.slice(0,-1).filter(c=>Math.min(c.bottom,last.bottom)-Math.max(c.top,last.top)>.5*Math.min(c.height,last.height));
   return {count:chars.length,lines:bands.length,gaps:bands.map(b=>({left:b.left-left,right:right-b.right})),peers:peers.length,
    edge:peers.length>0&&(rtl?last.right<=Math.min(...peers.map(c=>c.left))+1:last.left>=Math.max(...peers.map(c=>c.right))-1)};
  }
  const actual=geometry();
  const previous=el.getAttribute("dir");el.removeAttribute("dir");el.style.unicodeBidi="normal";const shell=geometry();
  el.dir=rtl?"rtl":"ltr";el.style.textAlign=document.documentElement.dir==="rtl"?"right":"left";const reference=geometry();
  if(previous===null)el.removeAttribute("dir");else el.dir=previous;
  el.style.removeProperty("text-align");el.style.removeProperty("unicode-bidi");
  return {actual,shell,reference,restored:geometry()};
 },rtl);
 console.log("SCALAR_WRAPPED_HOST_ALIGNMENT",JSON.stringify({dir,value,observed}));
 const edge=dir==="rtl"?"right":"left";
 assert.ok(observed.actual.lines>1&&observed.actual.peers>0&&observed.actual.edge&&observed.reference.edge,JSON.stringify(observed));
 assert.equal(observed.actual.count,[...value].filter(c=>/\S/u.test(c)).length);
 assert.equal(observed.reference.count,observed.actual.count);assert.equal(observed.shell.count,observed.actual.count);
 assert.ok([observed.actual,observed.shell,observed.reference,observed.restored].every(g=>g.gaps.every(b=>Math.abs(b[edge])<=1.5)),JSON.stringify({edge,observed}));
 await p.locator(".ap-json summary").click();assert.deepEqual(JSON.parse(await p.textContent(".ap-json pre")),data);
});

for(const dir of ["ltr","rtl"])for(const reverse of [false,true])
test("Scalar table mixed wrapped paragraphs · "+dir+" "+reverse,async t=>{
 const paragraphs=["The measured output includes several ordinary words followed by the result 12.5!","دليل تعليمي يشرح الملاحظات ومقارنة النتائج ومناقشة القراءات المسجلة 12.5!"];
 if(reverse)paragraphs.reverse();
 const value=paragraphs.join("\n"),data={columns:["Observation","Count"],rows:[[value,5]]};
 const p=await mount(t,320,{summary:"Observations",data});
 await p.evaluate(dir=>document.documentElement.dir=dir,dir);
 const cell=p.locator(".ap-result tbody td").first();
 const observed=await cell.evaluate(el=>{
  const bounds=el.getBoundingClientRect(),style=getComputedStyle(el);
  const left=bounds.left+parseFloat(style.paddingLeft)+parseFloat(style.borderLeftWidth);
  const right=bounds.right-parseFloat(style.paddingRight)-parseFloat(style.borderRightWidth);
  const walk=document.createTreeWalker(el,NodeFilter.SHOW_TEXT),range=new Range(),paragraphs=[[]];
  for(let n=walk.nextNode();n;n=walk.nextNode()){
   for(let i=0;i<n.length;i++){
    if(n.data[i]==="\n")paragraphs.push([]);
    if(/\s/u.test(n.data[i]))continue;
    range.setStart(n,i);range.setEnd(n,i+1);
    const r=range.getBoundingClientRect();
    if(!r.width||!r.height)throw Error("Missing visible character");
    const lines=paragraphs.at(-1);
    if(!lines.length||r.top>=lines.at(-1).bottom)lines.push({bottom:r.bottom,x:[]});
    lines.at(-1).x.push([r.left-left,right-r.right]);
   }
  }
  range.selectNodeContents(el);const selection=getSelection();selection.removeAllRanges();selection.addRange(range);
  const copy=selection.toString();selection.removeAllRanges();
  return {value:el.textContent,copy,paragraphs};
 });
 assert.equal(observed.value,value);assert.equal(observed.copy,value);assert.equal(observed.paragraphs.length,2);
 for(const [i,lines] of observed.paragraphs.entries()){
  assert.ok(lines.length>1,"Both paragraphs wrap");
  for(const {x} of lines)assert.ok(Math.abs(Math.min(...x.map(g=>g[dir==="rtl"?1:0])))<=1.5,JSON.stringify({dir,i,x}));
  const last=lines.at(-1).x;
  assert.ok(last.length>1);
  assert.equal(last.at(-1)[0]<last[0][0],i===Number(!reverse),"Terminal punctuation follows the paragraph direction");
 }
 await p.locator(".ap-json summary").click();assert.deepEqual(JSON.parse(await p.textContent(".ap-json pre")),data);
});

test("Scalar table keeps separators and bounds paragraph markup",async t=>{
 const text="Start \r\n\nשלום  \u2029End\n",long="Line\n".repeat(400);
 const data={columns:["Observation","Count"],rows:[[text,5],[long,1]]};
 const p=await mount(t,390,{summary:"Observations",data}),cells=p.locator(".ap-result tbody tr td:first-child");
 assert.deepEqual(await cells.allTextContents(),[text,"See JSON for details"]);
 assert.ok(await p.locator(".ap-result *").count()<50);
 await p.locator(".ap-json summary").click();assert.deepEqual(JSON.parse(await p.textContent(".ap-json pre")),data);
});

for(const width of [320,1180])
test("Scalar table authored line spacing · "+width,async t=>{
 const text="First\n\nNext\r\nLast\u2029Final";
 const data={columns:["Observation","Count"],rows:[[text,5]]};
 const p=await mount(t,width,{summary:"Observations",data});
 const observed=await p.locator(".ap-result tbody td").first().evaluate(el=>{
  const walk=document.createTreeWalker(el,NodeFilter.SHOW_TEXT),range=new Range(),tops=[];
  for(let n=walk.nextNode();n;n=walk.nextNode()){
   for(const word of n.data.matchAll(/\S+/gu)){
    range.setStart(n,word.index);range.setEnd(n,word.index+word[0].length);
    const b=range.getBoundingClientRect();
    if(!b.width||!b.height||!el.contains(document.elementFromPoint(b.left+b.width/2,b.top+b.height/2)))throw Error("Word is not reachable");
    tops.push(b.top);
   }
  }
  range.selectNodeContents(el);const selection=getSelection();selection.removeAllRanges();selection.addRange(range);
  const copy=selection.toString();selection.removeAllRanges();
  return {text:el.textContent,copy,line:parseFloat(getComputedStyle(el).lineHeight),tops};
 });
 assert.equal(observed.text,text);assert.equal(observed.copy,text);assert.equal(observed.tops.length,4);
 for(const [i,lines] of [2,1,1].entries()){
  assert.ok(Math.abs(observed.tops[i+1]-observed.tops[i]-lines*observed.line)<=1,JSON.stringify(observed));
 }
});
