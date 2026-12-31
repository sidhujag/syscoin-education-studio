// Exact shipped Knowledge reader, synthetic eligible cards and intercepted reads only.
const {before,after,test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {chromium}=require('playwright-core');
const root=path.join(__dirname,'../portal'),site='https://knowledge.example.invalid';
let browser;
before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
const prefix=String.fromCodePoint(...Array.from({length:64},(_,i)=>0x20000+i)),x=prefix+' X',y=prefix+' Y';
async function setup(t,width){
 const p=await browser.newPage({viewport:{width,height:760},offline:true,serviceWorkers:'block'}),requests=[],errors=[];
 p.on('pageerror',e=>errors.push(e.message));t.after(async()=>{try{assert.deepEqual(requests,[]);assert.deepEqual(errors,[]);}finally{await p.close();}});
 const shell=fs.readFileSync(root+'/index.html','utf8').match(/<dialog id="knowledge"[\s\S]*?<\/dialog>/)[0];
 await p.route('**/*',r=>{const u=new URL(r.request().url());if(u.origin===site&&u.pathname==='/')return r.fulfill({contentType:'text/html',body:'<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><link rel=stylesheet href="/style.css"><link rel=stylesheet href="/knowledge.css"><button id="top-knowledge">Knowledge</button><button id="open-knowledge">Open</button><button id="rail-knowledge">Rail</button><div id="side-knowledge"></div><dialog id="detail"><textarea id="draft"></textarea></dialog>'+shell});if(u.origin===site&&/^\/(style\.css|knowledge\.css|knowledge\.js|ui\.js)$/.test(u.pathname))return r.fulfill({path:root+u.pathname});requests.push(u.href);return r.abort();});
 await p.goto(site+'/');await p.evaluate(async({x,y})=>{
  const {knowledge}=await import('/knowledge.js');window.calls=[];window.writes=[];
  const row=(key,title,timestamp)=>({key,kind:'note',title,byline:'Reader',timestamp,summary:'Public comparative note',body:'Public comparative note',scope:'Studio',source:'',status:'reference',task_key:'',citation:key+' · '+title,revision:0,evidence:[]});
  const rows=[row('knowledge:2',y,1700000002),row('knowledge:1',x,1700000001)];
  window.reader=knowledge({api:async(op,body,query,write,signal)=>{if(op!=='knowledge'||body){writes.push([op,body]);throw Error('Unexpected action');}const q=new URLSearchParams(query);calls.push(Object.fromEntries(q));if(q.has('item'))return {item:rows.find(row=>row.key===q.get('item'))};
   if(window.holdQueries&&q.has('search'))await new Promise((resolve,reject)=>window.pendingQueries.push({search:q.get('search'),kind:q.get('kind'),signal,resolve,reject}));
   // Exact title match wins; a clipped common prefix matches both without an exact hit.
   const term=q.get('search')||'',items=rows.slice().sort((a,b)=>Number(b.title===term)-Number(a.title===term)||b.timestamp-a.timestamp);return {items,before:'',total:2,disputed:0};},allowed:()=>true,thread:()=>null,dock:()=>false,dismiss:()=>{},task:()=>{},showChat:()=>{},addCitation:()=>{}});
  reader.find();
 },{x,y});await p.locator('#knowledge-list .kb-card').first().waitFor();return p;
}
for(const [width,height,scale] of [[568,118,3],[320,180,2]])for(const dir of ['ltr','rtl'])
test('Knowledge edit after resize keeps the focused search visible '+width+' '+dir,async t=>{
 const p=await setup(t,width),field=p.locator('#knowledge-search');
 await field.focus();
 await p.evaluate(({dir,scale})=>{
  document.documentElement.dir=dir;
  const box=document.querySelector('#knowledge'),nodes=[box,...box.querySelectorAll('*')].filter(e=>e instanceof HTMLElement);
  const sizes=nodes.map(e=>parseFloat(getComputedStyle(e).fontSize));
  nodes.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+'px');
 },{dir,scale});
 await p.setViewportSize({width,height});
 const visible=()=>field.evaluate(async e=>{
  const {elementPlacement}=await import('/ui.js'),r=e.getBoundingClientRect();
  return e===document.activeElement&&elementPlacement(e)?.full&&e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
 });
 // No refocus or locator action that scrolls the field on the user's behalf.
 const count=await p.evaluate(()=>calls.length);
 await p.keyboard.insertText('a'.repeat(241));
 assert.equal(await field.getAttribute('aria-invalid'),'true');
 assert.ok(await visible());
 assert.equal(await p.evaluate(()=>calls.length),count);
 await field.evaluate(e=>e.setSelectionRange(0,e.value.length));
 await p.keyboard.insertText(x);
 await p.waitForFunction(q=>calls.at(-1)?.search===q,x);
 await p.locator('#knowledge-list .kb-card').first().waitFor();
 assert.ok(await visible());
 assert.equal(await field.inputValue(),x);
 assert.equal(await field.getAttribute('aria-invalid'),null);
 assert.deepEqual(await p.evaluate(()=>writes),[]);
});
for(const width of [320,1180])test('Knowledge native Unicode exact title search '+width,async t=>{
 const p=await setup(t,width),field=p.locator('#knowledge-search');await field.focus();await p.keyboard.insertText(x);
 const actual=await field.inputValue();await p.waitForFunction(()=>calls.some(q=>q.search));await p.locator('#knowledge-list .kb-card').first().waitFor();
 const query=await p.evaluate(()=>calls.filter(q=>q.search).map(q=>q.search)),first=await p.locator('#knowledge-list .kb-card').first().getAttribute('data-item');
 console.log('KNOWLEDGE_EXACT_SEARCH',JSON.stringify({width,requestedPoints:[...x].length,actualPoints:[...actual].length,queryPoints:query.map(q=>[...q].length),first}));
 assert.equal(actual,x);assert.deepEqual(query,[x]);assert.equal(first,'knowledge:1');assert.deepEqual(await p.evaluate(()=>writes),[]);
});
for(const width of [320,1180])test('Knowledge native codepoint cap, controls and composition '+width,async t=>{
 const p=await setup(t,width),field=p.locator('#knowledge-search'),status=p.locator('#knowledge-status');
 const read=()=>p.evaluate(()=>calls.slice()),identity=await field.elementHandle(),exact=String.fromCodePoint(0x20000).repeat(239)+'X',over=exact+'Y';
 const settle=()=>p.waitForTimeout(350);
 await field.focus();await p.keyboard.insertText('\u00a0'+exact+'\u0085');
 assert.equal(await field.inputValue(),'\u00a0'+exact+'\u0085');await p.waitForFunction(q=>calls.some(r=>r.search===q),exact);assert.equal(await field.getAttribute('aria-invalid'),null);
 await p.locator('#knowledge-list .kb-card').first().waitFor();let prior=await read();
 await field.selectText();await p.keyboard.insertText(over);assert.equal(await field.inputValue(),over);
 await status.getByText('Use up to 240 characters for knowledge search.',{exact:true}).waitFor();assert.equal(await field.getAttribute('aria-invalid'),'true');
 await field.press('Enter');await field.press('ArrowDown');assert.ok(await field.evaluate(e=>e===document.activeElement));
 await p.getByRole('button',{name:'Refresh',exact:true}).click();await settle();assert.deepEqual(await read(),prior);assert.equal(await field.inputValue(),over);
 for(const control of ['\u000b','\u000c']){
   await field.focus();await field.selectText();await p.keyboard.insertText(control+'topic'+control);
   await status.getByText('Use plain text for knowledge search.',{exact:true}).waitFor();await field.press('Enter');await settle();assert.deepEqual(await read(),prior);
 }
 const meaningful='\ufeff'+String.fromCodePoint(0x20000).repeat(239);
 await field.selectText();await p.keyboard.insertText(meaningful);await p.waitForFunction(q=>calls.some(r=>r.search===q),meaningful);assert.equal(await field.getAttribute('aria-invalid'),null);
 await p.locator('#knowledge-list .kb-card').first().waitFor();prior=await read();
 await field.focus();await field.selectText();const cdp=await p.context().newCDPSession(p);
 await cdp.send('Input.imeSetComposition',{text:x,selectionStart:x.length,selectionEnd:x.length});await settle();assert.equal(await field.inputValue(),x);assert.deepEqual(await read(),prior,'Uncommitted composition must not start a read');
 await cdp.send('Input.insertText',{text:x});await p.waitForFunction(q=>calls.some(r=>r.search===q),x);await settle();assert.equal(await field.inputValue(),x);assert.deepEqual((await read()).slice(prior.length),[{search:x}]);
 assert.equal(await field.getAttribute('aria-invalid'),null);assert.ok(await identity.evaluate(e=>e.isConnected));assert.deepEqual(await p.evaluate(()=>writes),[]);await cdp.detach();
});

for(const width of [320,1180])for(const mode of ["pending same","newer query","newer explicit","filter changed","failed retry","explicit first","first result"])
test("Knowledge pending exact search Enter "+width+" "+mode,async t=>{
 const p=await setup(t,width),field=p.locator("#knowledge-search"),list=p.locator("#knowledge-list .kb-card");
 await p.evaluate(()=>{window.pendingQueries=[];window.holdQueries=true;});
 await field.focus();await p.keyboard.insertText(x);
 if(mode==="explicit first")await field.press("Enter");
 await p.waitForFunction(()=>pendingQueries.length>=1);
 await field.press("Enter");await field.press("Enter");
 await p.waitForTimeout(100);
 const first=await p.evaluate(()=>pendingQueries.map(q=>({search:q.search,kind:q.kind,aborted:q.signal.aborted})));
 if(mode==="newer query"||mode==="newer explicit"){
  if(mode==="newer explicit")await p.clock.install();
  await field.selectText();await p.keyboard.insertText(y);
  if(mode==="newer explicit"){
   await field.press("Enter");assert.ok(await p.evaluate(q=>pendingQueries.some(r=>r.search===q),y),"Enter immediately flushes the newer edit");
  }
  await p.waitForFunction(q=>pendingQueries.some(r=>r.search===q),y);
  await p.evaluate(q=>pendingQueries.filter(r=>r.search===q).forEach(r=>r.resolve()),y);
  await list.first().waitFor();assert.equal(await list.first().getAttribute("data-item"),"knowledge:2");
  await p.evaluate(q=>pendingQueries.filter(r=>r.search===q).forEach(r=>r.resolve()),x);
  await p.waitForTimeout(100);assert.equal(await list.first().getAttribute("data-item"),"knowledge:2");
 }else if(mode==="filter changed"){
  await p.getByRole("button",{name:"Notes",exact:true}).click();
  await p.waitForFunction(()=>pendingQueries.some(r=>r.kind==="writing"));await field.focus();await field.press("Enter");
  const filtered=await p.evaluate(()=>pendingQueries.filter(r=>r.kind==="writing").map(r=>({search:r.search,aborted:r.signal.aborted})));
  await p.evaluate(()=>pendingQueries.filter(r=>r.kind==="writing").forEach(r=>r.resolve()));
  await list.first().waitFor();assert.equal(await list.first().getAttribute("data-item"),"knowledge:1");
  await p.evaluate(()=>pendingQueries.filter(r=>!r.kind).forEach(r=>r.resolve()));
  await p.waitForTimeout(100);assert.equal(await p.getByRole("button",{name:"Notes",exact:true}).getAttribute("aria-pressed"),"true");
  assert.deepEqual(filtered,[{search:x,aborted:false}]);
 }else if(mode==="failed retry"){
  await p.evaluate(()=>pendingQueries.forEach(r=>r.reject(Error("Synthetic read unavailable"))));
  await p.getByRole("button",{name:"Try again",exact:true}).waitFor();await field.focus();await field.press("Enter");
  await p.waitForFunction(n=>pendingQueries.length>n,first.length);
  await p.evaluate(()=>pendingQueries.at(-1).resolve());
  await list.first().waitFor();assert.equal(await list.first().getAttribute("data-item"),"knowledge:1");
 }else{
  await p.evaluate(()=>pendingQueries.forEach(r=>r.resolve()));
  await list.first().waitFor();assert.equal(await list.first().getAttribute("data-item"),"knowledge:1");
  if(mode==="first result"){
   await field.focus();await field.press("Enter");await p.waitForFunction(()=>calls.some(q=>q.item==="knowledge:1"));
   assert.deepEqual(await p.evaluate(()=>calls.filter(q=>q.item)),[{item:"knowledge:1"}]);
  }
 }
 const final=await p.evaluate(()=>calls.filter(q=>q.search).map(q=>q.search));
 console.log("KNOWLEDGE_PENDING_ENTER",JSON.stringify({width,mode,first,final}));
 assert.deepEqual(first,[{search:x,kind:null,aborted:false}]);
 assert.deepEqual(final,mode.startsWith("newer")?[x,y]:["failed retry","filter changed"].includes(mode)?[x,x]:[x]);
 assert.equal(await field.inputValue(),mode.startsWith("newer")?y:x);
 assert.deepEqual(await p.evaluate(()=>writes),[]);
});
