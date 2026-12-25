// Exact current search keyboard handler with an inert fictional result.
// No Apps mount, catalog query, invocation, network or actual records.
const {before,after,test}=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const {chromium}=require("playwright-core");
const dir=path.resolve(__dirname,"../portal"),source=fs.readFileSync(path.join(dir,"apps-shell.js"),"utf8"),css=["style","apps-shell"].map(f=>fs.readFileSync(path.join(dir,f+".css"),"utf8")).join("\n");
const handler=source.match(/    search\.onkeydown=e=>\{[\s\S]*?\n    \};/)[0];
let browser;before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});after(()=>browser?.close());
for(const width of [320,1180])for(const hasResult of [true,false])
for(const key of ["ArrowDown","Control+ArrowDown","Shift+ArrowDown","Alt+ArrowDown","Meta+ArrowDown","IME+ArrowDown"])
test("Apps chooser passive search · native "+key+" "+(hasResult?"result":"empty")+" at "+width,async t=>{
 const p=await browser.newPage({viewport:{width,height:340},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
 t.after(()=>p.close());const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
 await p.setContent('<!doctype html><html lang="en"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'\nmain{max-width:min(90vw,330px);margin:auto}</style><main class="apps-chooser"><input type="search" maxlength="160" autocomplete="off" id="control" aria-label="Native comparison" value="Fictional reading"><input type="search" maxlength="160" autocomplete="off" id="search" aria-label="Find app" value="Fictional reading"><div class="apps-found">'+(hasResult?'<button type="button" id="result">Fictional static result</button>':'<p>Nothing here.</p>')+'</div></main></html>');
 await p.evaluate(handler=>{const search=document.getElementById("search"),list=document.querySelector(".apps-found");new Function("search","list",handler)(search,list);
   window.trace=[];window.activations=[];document.addEventListener("keydown",e=>{if(e.key==="ArrowDown")trace.push({trusted:e.isTrusted,prevented:e.defaultPrevented,composing:e.isComposing,ctrl:e.ctrlKey,shift:e.shiftKey,alt:e.altKey,meta:e.metaKey});});
   document.addEventListener("click",e=>{activations.push(e.type);e.preventDefault();});
 },handler);
 const read=loc=>loc.evaluate(e=>({focus:document.activeElement===e,active:document.activeElement.id,text:e.value,start:e.selectionStart,end:e.selectionEnd,direction:e.selectionDirection}));
 const control=p.locator("#control"),search=p.locator("#search"),ime=key.startsWith("IME+");
 const session=ime?await p.context().newCDPSession(p):null;let native;
 for(const input of [control,search]){
   await input.focus();await input.evaluate(e=>e.setSelectionRange(2,7,"forward"));
   if(session)await session.send("Input.imeSetComposition",{text:"仮",selectionStart:1,selectionEnd:1});
   await p.keyboard.press(ime?"ArrowDown":key);
   if(input===control){
     native=await read(control);assert.ok(native.focus,"Independent native control must keep editing focus");
     if(session)await session.send("Input.imeSetComposition",{text:"",selectionStart:0,selectionEnd:0});
   }
 }
 const actual=await read(search),trace=await p.evaluate(()=>window.trace);
 if(session)await session.detach();
 assert.equal(trace.length,2);assert.ok(trace.every(e=>e.trusted&&e.composing===ime));
 assert.deepEqual([trace[1].ctrl,trace[1].shift,trace[1].alt,trace[1].meta],["Control","Shift","Alt","Meta"].map(m=>key.startsWith(m+"+")));
 // The native comparison is sampled before focus changes or ending its IME composition.
 if(key!=="ArrowDown"||!hasResult){
   assert.ok(actual.focus,JSON.stringify({key,actual,native,trace}));
   assert.deepEqual([actual.text,actual.start,actual.end,actual.direction],[native.text,native.start,native.end,native.direction]);
   assert.equal(trace[1].prevented,trace[0].prevented);
 }else{
   assert.equal(actual.active,"result");assert.equal(await p.locator("#result").evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")),true);
 }
 assert.deepEqual(await p.evaluate(()=>window.activations),[]);assert.deepEqual(requests,[]);
});
