// Detached shipped name controls and exact shared length check. No Channel
// or People panel, account, create, invitation, network or POST is mounted.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const portal=path.join(__dirname,"../portal"),read=n=>fs.readFileSync(path.join(portal,n),"utf8");
const html=read("index.html"),source=read("groups.js"),trim=read("ui.js").match(/export function trimUnicodeWhitespace\(value\)\{[\s\S]*?\n}/)[0].replace(/^export /,"");
const check=source.match(/function boundedName\(input,limit\)\{[\s\S]*?\n}/)?.[0]||"";
let browser;
before(async()=>browser=await(process.env.STUDIO_STATIC_WEBKIT==="1"?webkit:chromium).launch(process.env.STUDIO_STATIC_WEBKIT==="1"?{}:{executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
for(const [id,limit] of [["group-name",72],["people-name",60]])test("Channel names retain exact native Unicode drafts · "+id,async t=>{
 const p=await browser.newPage({offline:true,serviceWorkers:"block"}),requests=[];
 t.after(async()=>{try{assert.deepEqual(requests,[])}finally{await p.close()}});
 await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
 const markup=html.match(new RegExp('<input id="'+id+'"[^>]*>'))[0];
 await p.setContent('<form>'+markup+'</form>');
 await p.addScriptTag({content:trim+"\n"+check+"\nconst input=document.querySelector('input');window._check=()=>typeof boundedName==='function'?boundedName(input,"+limit+"):input.value.trim();input.addEventListener('input',_check);"});
 const field=p.locator("input"),edit=async value=>{
  await field.focus();await field.selectText();await p.keyboard.insertText(value);
  return {value:await field.inputValue(),valid:await field.evaluate(e=>e.checkValidity()),
   message:await field.evaluate(e=>e.validationMessage),payload:await p.evaluate(()=>_check())};
 };
 const char=String.fromCodePoint(0x20000),prefix=char.repeat(limit/2),exact=char.repeat(limit);
 for(const value of [prefix+String.fromCodePoint(0x20001),prefix+String.fromCodePoint(0x20002),exact,"A".repeat(limit)," Example "]){
  const actual=await edit(value);assert.equal(actual.value,value);assert.equal(actual.valid,true);assert.equal(actual.payload,value);
 }
 for(const value of [char.repeat(limit+1),"A".repeat(limit+1),exact+" A", "\u0085\ufeff"+exact,"\ufeff"+exact,exact+"\ufeff"]){
  const actual=await edit(value);assert.equal(actual.value,value);assert.equal(actual.valid,false);assert.equal(actual.payload,null);
  assert.equal(actual.message,"Use up to "+limit+" characters.");
 }
 for(const edge of [" ","\u0085","\u00a0"]){
  const value=edge+exact+[...edge].reverse().join(""),actual=await edit(value);
  assert.equal(actual.value,value);assert.equal(actual.valid,true);
  assert.equal(actual.payload,value,"Server owns outbound normalization");
 }
 for(const value of ["\ufeff","\ufeffNamed\ufeff","\ufeff\u0085Named\u0085\ufeff","A\u001cB","\u001cNamed","Named\u001c"]){
  const raw=await edit(value);assert.equal(raw.value,value);assert.equal(raw.payload,value,"Preserve raw FEFF and controls for server validation");
 }
 for(const value of [" ","\u0085","\u00a0"]){
  const raw=await edit(value);assert.equal(raw.value,value);assert.equal(raw.valid,false);assert.equal(raw.payload,null);
 }
 const over=await edit(exact+"Z");assert.equal(over.valid,false);
 await p.evaluate(()=>{document.querySelector("form").reset();_check();});
 assert.equal(await field.inputValue(),"");assert.equal(await field.evaluate(e=>e.validity.customError),false);
 assert.equal((await edit(exact)).valid,true);
});
