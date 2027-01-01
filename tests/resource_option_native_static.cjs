// Inert native select only; exact source projection, no resource panel startup,
// configuration, actions, actual inventory reads, or network requests.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict"),{test,before,after}=require("node:test"),{chromium}=require("playwright-core");
const root=path.join(__dirname,"../portal"),source=fs.readFileSync(path.join(root,"resources.js"),"utf8");
const a=source.indexOf("const serverLabel="),b=source.indexOf("export function resourcePanel",a),c=source.indexOf("  function syncServers("),d=source.indexOf("  const saveOrigin=",c);
assert.ok(a>=0&&b>a&&c>=0&&d>c);
const label=source.match(/const addServerLabel=.*?;/)[0];
const projection=label+source.slice(a,b)+source.slice(c,d);
const uiURL="data:text/javascript;base64,"+Buffer.from(fs.readFileSync(path.join(root,"ui.js"),"utf8")).toString("base64");
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const [width,count] of [[320,100],[1180,300]])test("Native inert Resources same-order option identity "+width,async t=>{
 const p=await browser.newPage({viewport:{width,height:760},offline:true,serviceWorkers:"block"});t.after(()=>p.close());
 const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
 await p.setContent('<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1"><button id="prior">Previous</button><label for="server">Server</label><select id="server"></select><button id="next">Next</button>');
 const result=await p.evaluate(async({count,projection,uiURL})=>{
  const {identitySuffixes,authoredDisplayName,line}=await import(uiURL),control=document.getElementById("server"),ids=Array.from({length:count},(_,i)=>"server-"+i.toString(16).padStart(16,"0")),selected=ids[Math.floor(count/2)];
  const servers=Object.fromEntries(ids.map((id,i)=>[id,{revision:1,configured:true,mode:"reporter",label:"Fictional build "+(i<2?"shared":i),online:true,last_seen:1800000000,metrics:{cores:4}}]));
  const nativeOption=window.Option,events=[],stats={allocations:0};
  for(const event of ["change","input"])control.addEventListener(event,e=>events.push([event,e.isTrusted]));
  const Option=function(...args){stats.allocations++;return new nativeOption(...args);};
  const draw=Function("$","identitySuffixes","authoredDisplayName","line","Option",projection+"\nlet inventory;return (next,selected)=>{inventory={servers:next};syncServers(selected);};")(id=>document.getElementById(id),identitySuffixes,authoredDisplayName,line,Option);
  draw(servers,selected);
  window.fixture={control,ids,selected,servers,draw,events,stats,snapshot:()=>[...control.options].map(o=>[o.value,o.textContent,o.disabled,o.defaultSelected])};
  return {selected,value:control.value,labels:fixture.snapshot()};
 },{count,projection,uiURL});
 assert.equal(result.value,result.selected);assert.equal(result.labels.length,count+1);
 await p.locator("#prior").focus();await p.keyboard.press("Tab");
 assert.ok(await p.locator("#server").evaluate(e=>document.activeElement===e&&e.matches(":focus-visible")));
 const measured=await p.evaluate(()=>{
  const {control,ids,selected,servers,draw,events,stats,snapshot}=fixture;
  const initial=snapshot(),old=[...control.options],records=[];
  const observer=new MutationObserver(rows=>records.push(...rows));observer.observe(control,{childList:true});
  const pulse=(next,selected,prior)=>{
   const before=stats.allocations;draw(next,selected);records.push(...observer.takeRecords());
   const data={allocated:stats.allocations-before,added:records.reduce((n,r)=>n+r.addedNodes.length,0),removed:records.reduce((n,r)=>n+r.removedNodes.length,0),retained:prior.filter((o,i)=>o===control.options[i]&&o.isConnected).length,active:document.activeElement===control,value:control.value,labels:snapshot()};
   records.length=0;return data;
  };
  servers[selected]={...servers[selected],metrics:{cores:9}};const equal=pulse(servers,selected,old);
  servers[selected]={...servers[selected],revision:2,label:"Fictional build shared"};const renamed=pulse(servers,selected,old),changedDisconnected=!old[ids.indexOf(selected)].isConnected;
  const previous=[...control.options];servers[ids[1]]={...servers[ids[1]],revision:2,label:"Fictional build distinct"};const unrelated=pulse(servers,selected,previous);
  const selectedRetained=previous[ids.indexOf(selected)]===control.selectedOptions[0];
  const reversed=Object.fromEntries(Object.entries(servers).reverse()),preReorder=[...control.options];const reordered=pulse(reversed,selected,preReorder);
  const firstDisconnected=!preReorder[0].isConnected;
  delete reversed[selected];const retired=pulse(reversed,selected,[...control.options]),empty=pulse({},control.value,[...control.options]);
  observer.disconnect();return {initial,ids,selected,equal,renamed,changedDisconnected,unrelated,selectedRetained,reordered,firstDisconnected,retired,empty,events};
 });
 const {initial,ids,selected,equal,renamed,changedDisconnected,unrelated,selectedRetained,reordered,firstDisconnected,retired,empty,events}=measured;
 assert.deepEqual(equal.labels,initial);assert.deepEqual([equal.allocated,equal.added,equal.removed,equal.retained],[0,0,0,count+1]);
 assert.equal(renamed.labels[ids.indexOf(selected)][1],"Fictional build shared · "+selected);
 assert.deepEqual(renamed.labels.filter(row=>row[0]!==selected),initial.filter(row=>row[0]!==selected));assert.ok(changedDisconnected);
 assert.equal(unrelated.labels[1][1],"Fictional build distinct");assert.deepEqual(unrelated.labels.filter(row=>row[0]!==ids[1]),renamed.labels.filter(row=>row[0]!==ids[1]));
 assert.deepEqual(reordered.labels,[...unrelated.labels.slice(0,-1).reverse(),unrelated.labels.at(-1)]);assert.ok(firstDisconnected);
 assert.deepEqual(retired.labels,reordered.labels.filter(row=>row[0]!==selected).map(row=>row[0]===ids[0]?[ids[0],"Fictional build shared",false,false]:row));assert.equal(retired.value,ids.at(-1));
 assert.deepEqual(empty.labels,[["new","+ Add a server",false,false]]);assert.equal(empty.value,"new");
 assert.ok([equal,renamed,unrelated,reordered,retired,empty].every(x=>x.active));assert.deepEqual(events,[]);
 await p.keyboard.press("Tab");assert.equal(await p.evaluate(()=>document.activeElement.id),"next");
 await p.keyboard.press("Shift+Tab");assert.equal(await p.evaluate(()=>document.activeElement.id),"server");
 assert.deepEqual(requests,[]);
 console.log("RESOURCE_NATIVE",JSON.stringify({width,count,renamed:[renamed.allocated,renamed.added,renamed.removed,renamed.retained],unrelated:[unrelated.allocated,unrelated.added,unrelated.removed,unrelated.retained],selectedRetained,events,requests}));
 assert.equal(renamed.value,selected);assert.equal(unrelated.value,selected);assert.equal(reordered.value,selected);
 assert.deepEqual([renamed.allocated,renamed.added,renamed.removed,renamed.retained],[1,1,1,count]);
 assert.deepEqual([unrelated.allocated,unrelated.added,unrelated.removed,unrelated.retained],[1,1,1,count]);assert.ok(selectedRetained);
});
