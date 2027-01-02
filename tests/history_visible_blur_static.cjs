// Detached exact History age-only branch: fictional ordinary preview rows,
// no application runtime, conversation opening, credentials or network.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict'),{test,before,after}=require('node:test'),{chromium}=require('playwright-core');
const read=n=>fs.readFileSync(path.join(__dirname,'../portal',n),'utf8'),src=read('app.js'),css=read('style.css'),ui='data:text/javascript;base64,'+Buffer.from(read('ui.js')).toString('base64');
const markup=read('index.html').match(/<dialog id="chat-history"[\s\S]*?<\/dialog>/)[0];
const cut=(a,b)=>{const i=src.indexOf(a),j=src.indexOf(b,i);assert.ok(i>=0&&j>i);return src.slice(i,j)};
const guards=cut('function historyReadingGuard(','function drawBriefing(next){'),elapsed=cut('function elapsed(t){','function avatar(p){'),branch=cut('if(historyProjection===historyKey&&!revealChats&&$("conversations").childElementCount){','  historyProjection=historyKey;');
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser.close());
for(const width of [390,1180])for(const backward of [false,true])for(const mode of ['changed age inside','changed age outside'])test('History exact visible blur clock passage '+[width,backward,mode].join(' '),async t=>{
 const host=await browser.newPage({viewport:{width,height:760},offline:true,serviceWorkers:'block',reducedMotion:'reduce',locale:'en-US'});t.after(()=>host.close());
 const requests=[],errors=[];host.on('pageerror',e=>errors.push(e.message));await host.route('**/*',r=>{requests.push(r.request().url());return r.abort()});
 await host.setContent('<!doctype html><style>body{margin:0}iframe{display:block;width:100%;height:700px;border:0}button{height:44px}</style><button id=parent-focus type=button>Other region</button><iframe></iframe>');
 const frame=host.frames()[1];await frame.setContent('<!doctype html><html dir="ltr"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style>'+markup+'</html>');
 await frame.evaluate(async({ui,guards,elapsed,branch})=>{
  const {node,channelTitle,selectableButton}=await import(ui),$=id=>document.getElementById(id),list=$('conversations'),activation=[];
  const now=1800000000,state={now},rows=[{id:3,at:now-20},{id:2,at:now-59},{id:1,at:now-100}];
  const clock=Function('$','state',elapsed+'\n'+guards+`const historyProjection='same',historyKey='same',revealChats=false;return {elapsed,refresh(now){state.now=now;${branch}}};`)($,state);
  for(const {id,at} of rows){
    const btn=node('div','lineitem'),copy=node('span','copy');btn.dataset.thread='group:'+id;
    const caption=node('strong');caption.append(node('bdi','',channelTitle('Reference group '+id,id,'# ')));
    copy.append(caption,node('small','','Ordinary reading '+id));
    const stamp=node('small','',clock.elapsed(at));stamp.dataset.workConversationAt=at;btn.append(copy,stamp);
    selectableButton(btn,e=>activation.push({id,trusted:e.isTrusted}));list.append(btn);
  }
  $('chat-history').showModal();$('history-close').focus();
  const native=document.getSelection.bind(document);window.guardQueries=0;
  document.getSelection=(...args)=>{if(new Error().stack.includes('readingPassageGuard'))guardQueries++;return native(...args)};
  window.copyRecords=[];document.addEventListener('copy',e=>{copyRecords.push({trusted:e.isTrusted,text:getSelection().toString()});e.preventDefault()},true);
  window.fixture={now,clock,rows:[...list.children],ages:[...list.children].map(e=>e.lastElementChild),activation};
 },{ui,guards,elapsed,branch});
 const preview=id=>frame.locator('#conversations [data-thread="group:'+id+'"] .copy small');
 await preview(3).waitFor();const coords=await frame.evaluate(({mode})=>{
  const p=id=>document.querySelector('#conversations [data-thread="group:'+id+'"] .copy small').firstChild;
  const pos=(n,i)=>{const r=new Range();r.setStart(n,i);r.setEnd(n,i+1);const q=r.getBoundingClientRect(),x=q.left+q.width*.25,y=q.top+q.height/2;return {x,y,hit:n.parentElement.contains(document.elementFromPoint(x,y))};};
  return {left:pos(p(3),1),right:pos(p(mode==='changed age inside'?1:2),12)};
 },{mode});
 assert.ok(coords.left.hit&&coords.right.hit,JSON.stringify(coords));
 const offset=await host.locator('iframe').boundingBox(),a=backward?coords.right:coords.left,b=backward?coords.left:coords.right;
 await host.mouse.move(a.x+offset.x,a.y+offset.y);await host.mouse.down();await host.mouse.move(b.x+offset.x,b.y+offset.y,{steps:15});await host.mouse.up();
 const before=await frame.evaluate(()=>{
  const s=getSelection(),f=fixture,r=s.rangeCount?s.getRangeAt(0):null,age=f.ages[1].firstChild;
  window.saved={anchor:s.anchorNode,focus:s.focusNode,a:s.anchorOffset,b:s.focusOffset,copy:s.toString(),direction:s.direction};
  return {copy:s.toString(),collapsed:s.isCollapsed,direction:s.direction,range:s.rangeCount,hasFocus:document.hasFocus(),inside:!!r&&document.getElementById('conversations').contains(s.anchorNode)&&document.getElementById('conversations').contains(s.focusNode),agePositive:!!r&&r.intersectsNode(age),ages:f.ages.map(x=>x.textContent)};
 });
 assert.ok(before.copy&&!before.collapsed&&before.range===1&&before.hasFocus&&before.inside&&before.direction===(backward?'backward':'forward'),JSON.stringify({coords,before}));
 assert.equal(before.agePositive,mode==='changed age inside');assert.deepEqual(before.ages,['Just now','Just now','1m ago']);
 assert.deepEqual(await frame.evaluate(()=>fixture.activation),[]);
 await host.keyboard.press('ControlOrMeta+c');await frame.waitForFunction(()=>copyRecords.length===1);
 assert.deepEqual(await frame.evaluate(()=>copyRecords),[{trusted:true,text:before.copy}]);
 await host.locator('#parent-focus').click();assert.equal(await host.evaluate(()=>document.activeElement.id),'parent-focus');
 const sample=()=>frame.evaluate(()=>{const s=getSelection(),v=saved,f=fixture;return {copy:s.toString(),collapsed:s.isCollapsed,range:s.rangeCount,direction:s.direction,exact:s.anchorNode===v.anchor&&s.focusNode===v.focus&&s.anchorOffset===v.a&&s.focusOffset===v.b,hasFocus:document.hasFocus(),visibility:document.visibilityState,rows:[...document.getElementById('conversations').children].every((row,i)=>row===f.rows[i]),ages:f.ages.map(x=>x.textContent)};});
 const blurred=await sample();assert.ok(!blurred.hasFocus&&blurred.visibility==='visible'&&blurred.exact&&blurred.copy===before.copy&&blurred.direction===before.direction,JSON.stringify(blurred));
 const writes=await frame.evaluate(()=>{guardQueries=0;fixture.clock.refresh(fixture.now);const equal=guardQueries;guardQueries=0;fixture.clock.refresh(fixture.now+5);const changed=guardQueries;return {equal,changed};});
 const after=await sample();assert.equal(await host.evaluate(()=>document.activeElement.id),'parent-focus');assert.ok(!after.hasFocus&&after.rows);assert.deepEqual(after.ages,['Just now','1m ago','1m ago']);assert.equal(writes.equal,0);
 await host.keyboard.press('Tab');assert.ok(await frame.evaluate(()=>document.hasFocus()),'native Tab re-enters child');
 const refocused=await sample();
 if(refocused.copy){await host.keyboard.press('ControlOrMeta+c');await frame.waitForFunction(()=>copyRecords.length===2);assert.deepEqual(await frame.evaluate(()=>copyRecords),[{trusted:true,text:before.copy},{trusted:true,text:refocused.copy}]);}
 else assert.deepEqual(await frame.evaluate(()=>copyRecords),[{trusted:true,text:before.copy}]);
 console.log('HISTORY_VISIBLE_BLUR',JSON.stringify({width,backward,mode,before,blurred,after,refocused,writes,copyRecords:await frame.evaluate(()=>copyRecords)}));
 assert.deepEqual(requests,[]);assert.deepEqual(errors,[]);assert.deepEqual(await frame.evaluate(()=>fixture.activation),[]);
 if(mode==='changed age inside'){assert.equal(after.copy,'');assert.equal(refocused.copy,'');}
 else{assert.ok(after.exact&&refocused.exact&&!after.collapsed&&!refocused.collapsed);assert.equal(after.copy,before.copy);assert.equal(refocused.copy,before.copy);assert.equal(after.direction,before.direction);assert.equal(refocused.direction,before.direction);}
});
