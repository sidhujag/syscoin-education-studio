// Detached actual option/read-label projection; no Resource panel, editor,
// connection, action, confirmation, network or POST is mounted or invoked.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const portal=path.join(__dirname,"../portal"),read=n=>fs.readFileSync(path.join(portal,n),"utf8");
const source=read("resources.js"),ui=read("ui.js"),css=read("style.css");
const helpers=[
 ui.match(/export const visibleName=[\s\S]*?\.trim\(\);/)[0],
 ui.match(/export function identitySuffixes\([\s\S]*?\n}/)[0],
 ui.match(/export const authoredDisplayName=[^\n]+/)[0],ui.match(/export const line=[^\n]+/)[0]
].map(s=>s.replace(/^export /,"")).join("\n");
const labels=source.match(/const addServerLabel=[\s\S]*?\n}\n/)?.[0]||"";
const options=source.match(/  function syncServers\([\s\S]*?\n  }/)?.[0];
const raw=source.match(/\$\("ssh-label"\)\.value=([^;]+);/)?.[1];
const identity=source.match(/    const label=target==="new"\?[\s\S]*?const identity=\[[^\n]+;/)?.[0];
assert.ok(options&&raw&&identity,"Exact source fragments");
const servers={
 "lab-a":{label:"Shared example",hostname:"Shared example"},
 "lab-b":{label:"Shared example",hostname:"machine-b"},
 "authored":{label:"Shared example · lab-a"},
 "space-a":{label:"Build  example"}, "space-b":{label:"Build example"},
 "blank":{label:"\u034f\u2800"}, "reserved":{label:"+ Add a server"},
 "unique":{label:"Other example"}, "fallback":{label:""}
};
const script='(()=>{const $=id=>document.getElementById(id);'+helpers+'\n'+labels+'\nlet inventory={servers:'+JSON.stringify(servers)+'};'+options+'\n'+
 'window._sync=(order,selected)=>{inventory.servers=Object.fromEntries(order.map(id=>[id,inventory.servers[id]]));syncServers(selected)};'+
 'window._read=()=>{const target=$("server").value,s=inventory.servers[target]||{},server=inventory.servers[target];'+identity+
 'return {raw:'+raw+',identity};};syncServers("lab-a");})();';
let browser;
before(async()=>browser=await(process.env.STUDIO_STATIC_WEBKIT==="1"?webkit:chromium).launch(process.env.STUDIO_STATIC_WEBKIT==="1"?{}:{executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
for(const width of [320,1180])test("Resource server exact labels preserve raw identity "+width,async t=>{
 const p=await browser.newPage({viewport:{width,height:640},offline:true,serviceWorkers:"block"}),requests=[];
 t.after(async()=>{await p.close();assert.deepEqual(requests,[])});
 await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
 await p.setContent('<style>'+css+'</style><main class="shell"><label for="server">Server</label><select id="server"></select><p id="server-state"></p></main>');
 await p.addScriptTag({content:script});
 const select=p.locator("#server"),readRows=()=>select.locator("option").evaluateAll(es=>Object.fromEntries(es.map(e=>[e.value,e.textContent])));
 const first=await readRows();assert.equal(first.new,"+ Add a server");assert.equal(first.unique,"Other example");assert.equal(first.fallback,"Fallback");
 assert.deepEqual(Object.keys(first),[...Object.keys(servers),"new"]);
 const observed={};
 for(const id of [...Object.keys(servers),"new"]){
  await select.selectOption(id);const current=await p.evaluate(()=>{const result=window._read();document.querySelector("#server-state").textContent=result.identity.join(" · ");return result});
  assert.equal(await select.inputValue(),id);assert.equal(await p.locator("#server-state").textContent(),current.identity.join(" · "));
  observed[id]=current;
 }
 console.log("RESOURCE_SERVER_LABELS",JSON.stringify({width,first,observed,ax:await select.ariaSnapshot()}));
 const normalize=s=>s.replace(/\p{Default_Ignorable_Code_Point}/gu,"").replace(/[\s\u2800]+/gu," ").trim().toLowerCase();
 assert.equal(new Set(Object.values(first).map(normalize)).size,Object.keys(first).length);
 for(const id of Object.keys(servers)){
  const {identity,raw}=observed[id],original=servers[id].label||id.charAt(0).toUpperCase()+id.slice(1);
  assert.equal(raw,original,"raw label never receives a generated suffix");
  assert.equal(identity[0],first[id],"exact choice label repeated outside select");
 }
 assert.deepEqual(observed["lab-a"].identity,[first["lab-a"]],"equal raw hostname not duplicated");
 assert.deepEqual(observed["lab-b"].identity,[first["lab-b"],"machine-b"]);
 assert.deepEqual(observed.new,{raw:"",identity:[]});
 await select.selectOption("lab-b");
 await p.evaluate(keys=>window._sync(keys,"lab-b"),Object.keys(servers).reverse());
 assert.equal(await select.inputValue(),"lab-b");
 assert.deepEqual(await readRows(),first,"stable labels across inventory reorder");
});
