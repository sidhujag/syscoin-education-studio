// Detached fictional native select labels only. Never mounts peerCompute,
// creates a grant form, invokes confirmation, or sends a request.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {test,before,after}=require("node:test"),{chromium,webkit}=require("playwright-core");
const source=fs.readFileSync(path.join(__dirname,"../portal/peer-compute.js"),"utf8");
const options=source.match(/(?:    const actorLabels=[^\n]+\n    const hostLabels=[^\n]+\n)?    agent\.replaceChildren\(new Option\("Choose an agent"[\s\S]*?    \}\)\);/)?.[0];
const capacity=source.match(/function capacity\(host\)\{[\s\S]*?\n}/)?.[0];
assert.ok(options&&capacity,"Exact source-shaped neutral select constructors");
const ui=fs.readFileSync(path.join(__dirname,"../portal/ui.js"),"utf8");
const labels=source.match(/function choiceLabels\(rows,prompt\)\{[\s\S]*?\n}\nconst choiceLabel=[^\n]+\nconst choiceContext=[^\n]+/)?.[0]||"";
const helpers=[
 ui.match(/export const visibleName=[\s\S]*?\.trim\(\);/)[0],
 ui.match(/export function identitySuffixes\([\s\S]*?\n}/)[0],
 ui.match(/export const authoredDisplayName=[^\n]+/)[0],
 ui.match(/export const line=[^\n]+/)[0]
].map(text=>text.replace(/^export /,"")).join("\n");
const data={
 actors:[{actor:"fictional-agent-a",name:"Same name"},{actor:"fictional-agent-b",name:"Same name"},{actor:"fictional-agent-c",name:"Other name"}],
 hosts:[{slot:"fictional-host-a",label:"Shared example",available:true,cores:4,load100:125,ram_available_mib:2048},{slot:"fictional-host-b",label:"Shared example",available:true,cores:4,load100:125,ram_available_mib:2048},{slot:"fictional-host-c",label:"Other example",available:true,cores:4,load100:125,ram_available_mib:2048}]
};
let browser;before(async()=>{browser=process.env.STUDIO_STATIC_WEBKIT==="1"?await webkit.launch():await chromium.launch({executablePath:process.env.CHROME_PATH})});after(()=>browser?.close());
for(const width of [320,1180])test("CPU chooser literal duplicate labels "+width,async t=>{
 const p=await browser.newPage({viewport:{width,height:640},offline:true,serviceWorkers:"block"}),requests=[];
 t.after(async()=>{await p.close();assert.deepEqual(requests,[])});
 await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
 await p.setContent('<label>Independent agent<select id="agent"></select></label><label>Approved CPU host<select id="machine"></select></label><small id="status"></small>');
 await p.addScriptTag({content:'(()=>{const agent=document.querySelector("#agent"),machine=document.querySelector("#machine"),data='+JSON.stringify(data)+';'+helpers+labels+options+capacity+';window._capacity=()=>capacity(data.hosts.find(h=>h.slot===machine.value));window._choiceContext=()=>typeof choiceContext==="function"?choiceContext(agent,machine):"";})();'});
 const results=[];
 for(const id of ["agent","machine"]){
  const select=p.locator("#"+id),rows=await select.locator("option").evaluateAll(es=>es.map(e=>({text:e.text,disabled:e.disabled,value:e.value})));
  assert.notEqual(rows[1].value,rows[2].value);
  assert.equal(rows[1].disabled,false);assert.equal(rows[2].disabled,false);
  assert.notEqual(rows[1].text,rows[3].text,"distinct label control");
  assert.equal(rows[3].text,id==="agent"?"Other name":"Other example","ordinary unique label unchanged");
  const a=[];
  for(const i of [1,2]){
   await select.selectOption(rows[i].value);
   a.push(await select.evaluate(e=>({text:e.selectedOptions[0].text,capacity:window._capacity(),context:window._choiceContext()})));
  }
  results.push({id,labels:[rows[1].text,rows[2].text],selected:a,ax:await select.ariaSnapshot()});
 }
 console.log("CPU_CHOICE_IDENTITY",JSON.stringify({width,results}));
 // An expected-red regression witness: require distinguishing choice text.
 assert.ok(results.every(r=>r.labels[0]!==r.labels[1]&&r.selected[0].text!==r.selected[1].text&&r.selected.every(c=>c.context.includes(c.text))),"Both exact identities need distinct user-facing choices and matching selected context");
});
