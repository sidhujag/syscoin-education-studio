// Exact passive Work clock-only display branch, no worklog runtime, task
// activation, query, actual data or operations. Synthetic display fields only.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict'),{test,before,after}=require('node:test'),{chromium}=require('playwright-core');
const read=n=>fs.readFileSync(path.join(__dirname,'../portal',n),'utf8'),src=read('worklog.js'),css=read('style.css'),ui='data:text/javascript;base64,'+Buffer.from(read('ui.js')).toString('base64');
const cut=(a,b)=>{const i=src.indexOf(a),j=src.indexOf(b,i);assert.ok(i>=0&&j>i);return src.slice(i,j)},clockDefs=cut('const taskDateOptions=','function validReport('),branch=cut('if(mark===signature&&previous===page){','      let box=node("div","task-page")'),title=cut('  function title(card,timestamp,showKey=false){','  function status(card){'),types=src.match(/^const types=.*;$/m)[0],visible=cut('function visibleTaskTitle(card){','// The assignment receipt');
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser.close());
for(const [width,height,scale,dir,locale] of [[320,640,2,'rtl','ar-EG'],[1180,640,1,'ltr','en-US']])for(const clockMode of ['age'])for(const backward of [false,true])for(const mode of ['title','zero-start','kind-title','whole-from-kind','suffix-start','suffix-interior','zero-end','element-before','element-after','outside',...(width===1180?['trusted-cross']:[])])test('Work leading insertion clock passage '+[width,clockMode,backward,mode].join(' '),async t=>{
 const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:'block',reducedMotion:'reduce',locale});t.after(()=>p.close());const req=[],errors=[];p.on('pageerror',e=>errors.push(e.message));await p.route('**/*',r=>{req.push(r.request().url());return r.abort()});
 await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><dialog id="team-task"><div class="row"><button id="team-task-close" class="quiet">‹ Back to Team</button></div><div id="team-task-work"><div class="task-page"><div class="task-nav"><strong id="work-heading">All tasks</strong><button type="button" class="task-action task-refresh">Refresh</button></div><div class="task-cards"></div></div></div></dialog></html>');
 const cdp=await p.context().newCDPSession(p);await cdp.send('Emulation.setTimezoneOverride',{timezoneId:'UTC'});await p.evaluate(async({ui,clockDefs,branch,title,types,visible,scale,clockMode})=>{
  const {node,authoredDisplayName,spliceSelectedText}=await import(ui),root=document.getElementById('team-task-work'),box=document.getElementById('team-task'),grid=root.querySelector('.task-cards'),heading=document.getElementById('work-heading');
  const updated=clockMode==='age'||clockMode==='steady'||clockMode==='tooltip'?1800000000:Date.UTC(2026,10,10,3,4)/1000,observed=clockMode==='age'?updated+120:clockMode==='steady'||clockMode==='tooltip'?updated+10:updated+9*86400;
  const card={key:"peer:31",title:"Read synthetic public reference notes",updated,state:"working",closed:false,creator:"dev-1",supervisor:"coordinator",assignees:["eng"],stamp:"stable",audience:"studio"};
  const make=Function('node','authoredDisplayName','spliceSelectedText','root','updated','observed',types+'\n'+visible+'\n'+clockDefs+'\n'+title+`
   const m=null,page={},previous=page,mark="same",signature=mark;let clockFormat=JSON.stringify(taskClockFormatter().resolvedOptions());
   const clock=taskClockFormatter(),stamp=taskTimeFormatter(observed,clock);
   return {card(row){const item=node("button","task-card");item.type="button";item.dataset.key=row.key;
     item.append(title(row,stamp,false),node("strong","",visibleTaskTitle(row)));
     const sub=node("div","task-byline");sub.append(node("span","task-state","Working"),node("span","task-team","Sam"));item.append(sub);return item;},refresh(observed){${branch}}};`)(node,authoredDisplayName,spliceSelectedText,root,updated,observed);
  const item=make.card(card),other=make.card({...card,key:'peer:32',title:'Check independent public notes'});grid.append(item,other);box.showModal();
  const els=[box,...box.querySelectorAll('*')],sizes=els.map(e=>parseFloat(getComputedStyle(e).fontSize));els.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+'px');
  window.held={item,other,heading,root,time:item.querySelector('time'),title:item.querySelector('strong').firstChild,kind:item.querySelector('.task-byline span').firstChild,age:item.querySelector('time').firstChild,observed,updated};window.refresh=make.refresh;window.copyRecords=[];window.selectionQueries=0;const get=document.getSelection.bind(document);document.getSelection=()=>{selectionQueries++;return get()};window.clicks=[];document.addEventListener('copy',e=>{copyRecords.push({trusted:e.isTrusted,text:getSelection().toString()});e.preventDefault()},true);document.addEventListener('click',e=>{clicks.push({target:e.target.tagName,card:e.target.closest('.task-card')?.dataset.key||null,trusted:e.isTrusted});e.preventDefault()},true);
 },{ui,clockDefs,branch,title,types,visible,scale,clockMode});
 await p.locator('#team-task-close').focus();await p.keyboard.press('Tab');assert.ok(await p.locator('.task-refresh').evaluate(e=>e===document.activeElement));await p.keyboard.press('Tab');assert.ok(await p.evaluate(()=>document.activeElement===held.item&&held.item.matches(':focus-visible')));
 const sample=()=>p.evaluate(()=>{const s=getSelection(),h=held;return {text:s.toString(),collapsed:s.isCollapsed,anchor:s.anchorNode===h.title?'title':s.anchorNode===h.age?'age':s.anchorNode===h.kind?'kind':s.anchorNode===h.time?'time':s.anchorNode?.nodeName,focus:s.focusNode===h.title?'title':s.focusNode===h.age?'age':s.focusNode===h.kind?'kind':s.focusNode===h.time?'time':s.focusNode?.nodeName,offsets:[s.anchorOffset,s.focusOffset],direction:s.direction,cardFocus:document.activeElement===h.item,cardSame:h.item.isConnected&&h.item.querySelector('strong').firstChild===h.title,age:h.time.textContent,ageSame:h.time.firstChild===h.age,title:h.time.title,scroll:h.root.scrollTop,clicks:clicks.slice()};});
 if(mode==='trusted-cross'){
   // Physical selection across title and age, not a synthesized selection.
   // Any native click on the task itself would have opened a real task; this
   // inert diagnostic records that and must not claim a reachable retained visit.
   const coords=await p.evaluate(()=>{const h=held,coord=(n,offset)=>{const q=new Range();q.setStart(n,offset);q.setEnd(n,offset+1);const r=q.getBoundingClientRect();const at=document.elementFromPoint(r.x+r.width*.25,r.y+r.height/2);return {x:r.x+r.width*.25,y:r.y+r.height/2,hit:!!at?.closest('.task-card'),textHit:n.parentElement.contains(at)};};return {age:coord(h.heading.firstChild,1),title:coord(h.title,8)};});
   assert.ok(coords.age.textHit&&coords.title.textHit&&!coords.age.hit&&coords.title.hit,JSON.stringify({width,clockMode,coords}));
   const a=backward?coords.title:coords.age,b=backward?coords.age:coords.title;await p.mouse.move(a.x,a.y);await p.mouse.down();await p.mouse.move(b.x,b.y,{steps:10});await p.mouse.up();const selected=await sample();assert.ok(!selected.collapsed&&selected.text&&selected.text.includes(selected.age));assert.ok(selected.clicks.every(c=>!c.card),JSON.stringify(selected));
   await p.keyboard.press('ControlOrMeta+c');await p.waitForFunction(()=>copyRecords.length>=1);assert.deepEqual(await p.evaluate(()=>copyRecords),[{trusted:true,text:selected.text}]);
   if(clockMode==='timezone'||clockMode==='tooltip'){await cdp.send('Emulation.setTimezoneOverride',{timezoneId:''});await cdp.send('Emulation.setTimezoneOverride',{timezoneId:'America/Los_Angeles'});}
   await p.evaluate(clockMode=>refresh(held.observed+(clockMode==='age'||clockMode==='steady'?600:0)),clockMode);const after=await sample();
   if(!after.collapsed&&after.text){await p.keyboard.press('ControlOrMeta+c');await p.waitForFunction(()=>copyRecords.length>=2);assert.deepEqual(await p.evaluate(()=>copyRecords),[{trusted:true,text:selected.text},{trusted:true,text:after.text}]);}
   console.log('WORK_CARD_TRUSTED_CROSS',JSON.stringify({width,clockMode,backward,coords,selected,after}));assert.equal(after.text,'','Changed selected age must not silently change a trusted copied passage');assert.deepEqual(req,[]);assert.deepEqual(errors,[]);return;
 }
 const initial=await p.evaluate(({mode,backward,clockMode})=>{const h=held,s=getSelection();
  let a=mode==='title'?h.title:mode==='kind-title'||mode==='zero-start'?h.kind:h.age,b=mode==='age-only'||mode==='zero-start'?h.age:h.title,from=mode==='title'?2:mode==='zero-end'?a.length:clockMode==='timezone'&&['age-title','age-only'].includes(mode)?0:1,to=mode==='zero-start'?0:b===h.age?Math.max(2,b.length-1):12;
  if(mode==='date-prefix'||mode==='date-suffix'||mode==='suffix-title'){const old=h.age.data,next=new Date(h.updated*1000).toLocaleDateString(undefined,{month:'short',day:'numeric',year:'numeric',timeZone:'America/Los_Angeles'});let first=0,last=old.length,newLast=next.length;while(first<last&&first<newLast&&old[first]===next[first])first++;while(last>first&&newLast>first&&old[last-1]===next[newLast-1]){last--;newLast--;}a=h.age;b=mode==='suffix-title'?h.title:h.age;from=mode==='date-prefix'?0:last;to=mode==='date-prefix'?first:mode==='suffix-title'?12:old.length;if(mode!=='suffix-title'&&to<=from||mode==='suffix-title'&&last>=old.length)throw Error('No unchanged date substring for '+mode+' '+old+' vs '+next);}
  if(mode==='whole-from-kind'){a=h.kind;b=h.age;from=1;to=h.age.length;}
  if(mode==='suffix-start'){a=b=h.age;from=0;to=h.age.length;}
  if(mode==='suffix-interior'){a=b=h.age;from=1;to=h.age.length;}
  if(mode==='element-before'){a=h.kind;b=h.time;from=1;to=0;}
  if(mode==='element-after'){a=h.time;b=h.title;from=0;to=12;}
  if(mode==='outside'){a=b=document.getElementById('team-task-close').firstChild;from=1;to=a.length;}
  if(backward)s.setBaseAndExtent(b,to,a,from);else s.setBaseAndExtent(a,from,b,to);window.savedSelection={a:s.anchorNode,f:s.focusNode,ao:s.anchorOffset,fo:s.focusOffset,direction:s.direction,text:s.toString()};return s.toString();},{mode,backward,clockMode});
 assert.ok(initial);const before=await sample();assert.equal(before.age,'2m ago');assert.ok(before.cardFocus&&before.cardSame&&!before.collapsed);
 await p.keyboard.press('ControlOrMeta+c');await p.waitForFunction(()=>copyRecords.length>=1);assert.deepEqual(await p.evaluate(()=>copyRecords),[{trusted:true,text:initial}]);
 if(clockMode==='timezone'||clockMode==='tooltip'){await cdp.send('Emulation.setTimezoneOverride',{timezoneId:''});await cdp.send('Emulation.setTimezoneOverride',{timezoneId:'America/Los_Angeles'});}
 const writes=await p.evaluate(clockMode=>{const h=held,watch=new MutationObserver(()=>{});watch.observe(h.root,{subtree:true,childList:true,characterData:true,attributes:true,attributeFilter:['title']});selectionQueries=0;refresh(h.observed+(clockMode==='age'||clockMode==='steady'?600:0));const entries=watch.takeRecords();watch.disconnect();return {queries:selectionQueries,text:entries.filter(e=>e.type==='characterData'||e.type==='childList').length,attributes:entries.filter(e=>e.type==='attributes').length};},clockMode);
 const after=await sample(),unchanged=clockMode==='steady'||clockMode==='tooltip'||['title','zero-end','zero-start','suffix-start','suffix-interior','element-before','outside'].includes(mode);
 const identities=await p.evaluate(()=>{const s=getSelection(),q=savedSelection;return {anchor:s.anchorNode===q.a,focus:s.focusNode===q.f};});
 console.log('WORK_CARD_CLOCK_PASSAGE',JSON.stringify({width,clockMode,backward,mode,before,after,writes,identities}));
 assert.ok(after.cardFocus&&after.cardSame);assert.ok(writes.queries<=1);
 if(clockMode==='steady'||clockMode==='tooltip'){assert.equal(after.age,before.age);assert.equal(after.ageSame,true);assert.equal(writes.queries,0);assert.equal(writes.text,0);if(clockMode==='tooltip'){assert.notEqual(after.title,before.title);assert.equal(writes.attributes,2);}else{assert.equal(after.title,before.title);assert.equal(writes.attributes,0);}}
 else assert.equal(after.age,'12m ago');
 if(unchanged){
  assert.equal(after.text,before.text,'Unchanged positive copied passage must remain exact');
  assert.equal(after.direction,before.direction);
  assert.deepEqual(identities,{anchor:true,focus:true});
  const delta=after.age.length-before.age.length,oldAgeEnd=before.age.length;
  const expected=before.offsets.map((n,i)=>['suffix-start','suffix-interior'].includes(mode)||mode==='zero-end'&&(backward?i===1:i===0)?n+delta:n);
  assert.deepEqual(after.offsets,expected);
  await p.keyboard.press('ControlOrMeta+c');await p.waitForFunction(()=>copyRecords.length>=2);assert.deepEqual(await p.evaluate(()=>copyRecords),[{trusted:true,text:initial},{trusted:true,text:initial}]);
 }else assert.equal(after.text,'','Changed positive selected age must retire rather than change the copied passage');
 if(clockMode==='steady'||clockMode==='tooltip')assert.equal(after.ageSame,true);
 // Changed labels preserve the time element and only candidate changed Text
 // identity. Baseline may replace the old time Text; semantic assertions
 // above distinguish relevant loss from an allocation detail.
 assert.deepEqual(req,[]);assert.deepEqual(errors,[]);assert.deepEqual(after.clicks,[]);
});
