// Native editing of the exact label control and length check only. No Resource
// panel or save/pair/connect handler is mounted, and all requests are blocked.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const portal=path.join(__dirname,"../portal"),read=n=>fs.readFileSync(path.join(portal,n),"utf8");
const field=read("index.html").match(/<input id="ssh-label"[^>]*>/)[0],source=read("resources.js");
const checker=source.match(/  function checkServerLabel\(\)\{[\s\S]*?\n  }\n  \$\("ssh-label"\)\.addEventListener\("input",checkServerLabel\);/)?.[0]||"";
let browser;
before(async()=>browser=await(process.env.STUDIO_STATIC_WEBKIT==="1"?webkit:chromium).launch(process.env.STUDIO_STATIC_WEBKIT==="1"?{}:{executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
async function setup(t){
 const p=await browser.newPage({offline:true,serviceWorkers:"block"}),requests=[];
 t.after(async()=>{try{assert.deepEqual(requests,[])}finally{await p.close()}});
 await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
 await p.setContent('<form id="ssh"><label for="ssh-label">Team label</label>'+field+'</form>');
 await p.addScriptTag({content:'const $=id=>document.getElementById(id);'+checker+
  ';window._canonical=()=>typeof checkServerLabel==="function"?checkServerLabel():$("ssh-label").value.trim();'});
 const input=p.locator("#ssh-label"),edit=async value=>{
  await input.focus();await input.selectText();await p.keyboard.insertText(value);
  return {value:await input.inputValue(),valid:await input.evaluate(e=>e.checkValidity()),
   message:await input.evaluate(e=>e.validationMessage),canonical:await p.evaluate(()=>window._canonical())};
 };
 return {p,input,edit};
}
const ideograph=String.fromCodePoint(0x20000),common=ideograph.repeat(23);
test("Resource label native editing preserves distinct valid supplementary labels",async t=>{
 const {edit}=await setup(t);
 for(const value of [common+String.fromCodePoint(0x20001),common+String.fromCodePoint(0x20002),
  ideograph.repeat(47),"A".repeat(47)," Team server "]) {
  const actual=await edit(value);assert.equal(actual.value,value);assert.equal(actual.valid,true);
  assert.equal(actual.canonical,value.trim());
 }
});
test("Resource label native editing retains over-limit drafts without accepting a clipped prefix",async t=>{
 const {edit}=await setup(t);
 for(const value of [ideograph.repeat(48),"A".repeat(48),ideograph.repeat(47)+" A"]){
  const actual=await edit(value);assert.equal(actual.value,value);assert.equal(actual.valid,false);
  assert.equal(actual.message,"Use up to 47 characters.");assert.equal(actual.canonical,null);
 }
 const corrected=ideograph.repeat(47),actual=await edit(corrected);
 assert.equal(actual.value,corrected);assert.equal(actual.valid,true);assert.equal(actual.message,"");
 // The unchanged outbound JS trim is followed by Python strip at the
 // server; these additional edge spaces must not consume the 47-point cap.
 for(const edge of [" ","\u0085","\u001c","\u001d","\u001e","\u001f","\ufeff","\ufeff\u0085\u001c"]){
  const spaced=edge+corrected+[...edge].reverse().join(""),actual=await edit(spaced);
  assert.equal(actual.value,spaced);assert.equal(actual.valid,true,"Valid edge "+JSON.stringify(edge));
  assert.equal(actual.canonical,corrected);
 }
 // FEFF sheltered behind Python-only whitespace was not removed by the
 // original JS trim; do not broaden that legacy normalization.
 const sheltered="\u0085\ufeff"+corrected,unchanged=await edit(sheltered);
 assert.equal(unchanged.value,sheltered);assert.equal(unchanged.valid,false);assert.equal(unchanged.canonical,null);
 // Interior whitespace still counts. It cannot disguise an over-limit label.
 for(const middle of ["\u0085","\u001c","\u001d","\u001e","\u001f"]){
  const invalid=ideograph.repeat(23)+middle+ideograph.repeat(24),actual=await edit(invalid);
  assert.equal(actual.value,invalid);assert.equal(actual.valid,false);assert.equal(actual.canonical,null);
  const shortInvalid="A"+middle+"B",short=await edit(shortInvalid);
  assert.equal(short.value,shortInvalid);assert.equal(short.canonical,shortInvalid,"Leave syntax refusal to server; never normalize an interior control");
 }
});
