// Exact passive Work clock-only display branch, no worklog runtime, task
// activation, query, actual data or operations. Synthetic display fields only.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict'),{test,before,after}=require('node:test'),{chromium}=require('playwright-core');
const read=n=>fs.readFileSync(path.join(__dirname,'../portal',n),'utf8'),src=read('worklog.js'),css=read('style.css'),ui='data:text/javascript;base64,'+Buffer.from(read('ui.js')).toString('base64');
const html=read('index.html'),teamMarkup=html.match(/<dialog id="team-task"[\s\S]*?<\/dialog>/)[0],directoryMarkup=html.match(/<details class="learn learn-item" id="task-directory"[\s\S]*?<\/details>/)[0].replace(' hidden>',' open>');
const cut=(a,b)=>{const i=src.indexOf(a),j=src.indexOf(b,i);assert.ok(i>=0&&j>i);return src.slice(i,j)},clockDefs=cut('const taskDateOptions=','function validReport('),branch=cut('if(mark===signature&&previous===page){','      let box=node("div","task-page")'),title=cut('  function title(card,timestamp,showKey=false){','  function status(card){'),types=src.match(/^const types=.*;$/m)[0],visible=cut('function visibleTaskTitle(card){','// The assignment receipt');
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser.close());
for(const [width,height,scale,dir,locale] of [[390,760,1,'rtl','ar-EG'],[1180,760,1,'ltr','en-US']])for(const layout of ['directory','team'])for(const backward of [false,true])for(const mode of ['trusted-cross','zero-before','zero-insertion','outside','title','suffix','cross-insertion'])for(const clockMode of [['suffix','cross-insertion','zero-insertion'].includes(mode)?'insertion':'age'])test('Work exact outer-reader clock passage '+[width,layout,clockMode,backward,mode].join(' '),async t=>{
 const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:'block',reducedMotion:'reduce',locale});t.after(()=>p.close());const req=[],errors=[];p.on('pageerror',e=>errors.push(e.message));await p.route('**/*',r=>{req.push(r.request().url());return r.abort()});
 await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'\nbody{display:block;overflow:auto}</style>'+ (layout==='team'?teamMarkup:'<main class="shell"><section class="panel" id="work-tools"><div class="row"><h2 id="work-tools-heading">Tasks &amp; updates</h2></div>'+directoryMarkup+'</section></main>')+'</html>');
 const cdp=await p.context().newCDPSession(p);await cdp.send('Emulation.setTimezoneOverride',{timezoneId:'UTC'});await p.evaluate(async({ui,clockDefs,branch,title,types,visible,scale,clockMode,layout,backward,mode})=>{
  const {node,authoredDisplayName,spliceSelectedText}=await import(ui),root=document.getElementById(layout==='team'?'team-task-work':'directory-work'),box=document.getElementById(layout==='team'?'team-task':'task-directory');
  const page=node('div','task-page'),nav=node('div','task-nav'),heading=node('strong','','All tasks'),refresh=node('button','task-action task-refresh','Refresh'),grid=node('div','task-cards');refresh.type='button';nav.append(heading,refresh);page.append(nav,grid);root.append(page);
  const detail=layout==="directory"&&backward&&mode==="trusted-cross";
  const outside=layout==='team'?box.querySelector('#team-task-close'):box.querySelector(':scope > summary');
  const updated=1800000000,observed=updated+(clockMode==='insertion'?120:59);
  const card={key:"peer:31",title:"Read synthetic public reference notes",updated,state:"working",closed:false,creator:"dev-1",supervisor:"coordinator",assignees:["eng"],stamp:"stable",audience:"studio"};
  const make=Function('node','authoredDisplayName','spliceSelectedText','root','updated','observed',types+'\n'+visible+'\n'+clockDefs+'\n'+title+`
   const m=null,page={},previous=page,mark="same",signature=mark;let clockFormat=JSON.stringify(taskClockFormatter().resolvedOptions());
   const clock=taskClockFormatter(),stamp=taskTimeFormatter(observed,clock);
   return {detail(row){const h=node("h4","task-title",visibleTaskTitle(row));h.tabIndex=-1;h.dataset.workControl="detail:title:"+row.key;return {meta:title(row,stamp,true),h};},card(row){const item=node("button","task-card");item.type="button";item.dataset.key=row.key;
     item.append(title(row,stamp,false),node("strong","",visibleTaskTitle(row)));
     const sub=node("div","task-byline");sub.append(node("span","task-state","Working"),node("span","task-team","Sam"));item.append(sub);return item;},refresh(observed){${branch}}};`)(node,authoredDisplayName,spliceSelectedText,root,updated,observed);
  let item,other=null,titleElement;
  if(detail){const {meta,h}=make.detail(card),back=node("button","task-action task-back","‹ Tasks");back.type="button";nav.replaceChildren(back,refresh);grid.remove();page.append(meta,h,node("span","task-state","Working"));item=page;titleElement=h;}
  else{item=make.card(card);other=make.card({...card,key:'peer:32',title:'Check independent public notes'});grid.append(item,other);titleElement=item.querySelector('strong');}
  if(layout==='team')box.showModal();
  const els=[box,...box.querySelectorAll('*')],sizes=els.map(e=>parseFloat(getComputedStyle(e).fontSize));els.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+'px');
  window.held={detail,item,other,heading,root,outside,titleElement,time:item.querySelector('time'),title:titleElement.firstChild,kind:item.querySelector('.task-byline span').firstChild,age:item.querySelector('time').firstChild,observed,updated};window.refresh=make.refresh;window.copyRecords=[];window.selectionQueries=0;const get=document.getSelection.bind(document);document.getSelection=()=>{selectionQueries++;return get()};window.clicks=[];document.addEventListener('copy',e=>{copyRecords.push({trusted:e.isTrusted,text:getSelection().toString()});e.preventDefault()},true);document.addEventListener('click',e=>{clicks.push({target:e.target.tagName,card:e.target.closest('.task-card')?.dataset.key||null,control:!!e.target.closest('button,summary,a'),trusted:e.isTrusted});e.preventDefault()},true);
 },{ui,clockDefs,branch,title,types,visible,scale,clockMode,layout,backward,mode});
 await p.evaluate(()=>held.outside.focus());if(await p.evaluate(()=>held.detail)){await p.keyboard.press('Tab');assert.ok(await p.locator('.task-back').evaluate(e=>e===document.activeElement));await p.keyboard.press('Tab');assert.ok(await p.locator('.task-refresh').evaluate(e=>e===document.activeElement));}else{await p.keyboard.press('Tab');assert.ok(await p.locator('.task-refresh').evaluate(e=>e===document.activeElement));await p.keyboard.press('Tab');assert.ok(await p.evaluate(()=>document.activeElement===held.item&&held.item.matches(':focus-visible')));}
 const sample=()=>p.evaluate(()=>{const s=getSelection(),h=held;return {text:s.toString(),collapsed:s.isCollapsed,anchor:s.anchorNode===h.title?'title':s.anchorNode===h.age?'age':s.anchorNode===h.kind?'kind':s.anchorNode===h.time?'time':s.anchorNode?.nodeName,focus:s.focusNode===h.title?'title':s.focusNode===h.age?'age':s.focusNode===h.kind?'kind':s.focusNode===h.time?'time':s.focusNode?.nodeName,offsets:[s.anchorOffset,s.focusOffset],direction:s.direction,cardFocus:document.activeElement===h.item,active:document.activeElement.id||document.activeElement.tagName,cardSame:h.item.isConnected&&h.titleElement.firstChild===h.title,age:h.time.textContent,ageSame:h.time.firstChild===h.age,title:h.time.title,scroll:h.root.scrollTop,clicks:clicks.slice()};});
 if(mode==='trusted-cross'){
   // Physical selection across title and age, not a synthesized selection.
   // Any native click on the task itself would have opened a real task; this
   // inert diagnostic records that and must not claim a reachable retained visit.
   const coords=await p.evaluate(()=>{const h=held,coord=(n,offset)=>{const q=new Range();q.setStart(n,offset);q.setEnd(n,offset+1);const r=q.getBoundingClientRect();const at=document.elementFromPoint(r.x+r.width*.25,r.y+r.height/2);return {x:r.x+r.width*.25,y:r.y+r.height/2,hit:!!at?.closest('.task-card'),textHit:n.parentElement.contains(at)};};return {age:coord(h.outside.firstChild,1),title:coord(h.title,8)};});
   assert.ok(coords.age.textHit&&coords.title.textHit&&!coords.age.hit&&(layout==='directory'&&backward?!coords.title.hit:coords.title.hit),JSON.stringify({width,clockMode,coords}));
   const a=backward?coords.title:coords.age,b=backward?coords.age:coords.title;await p.mouse.move(a.x,a.y);await p.mouse.down();await p.mouse.move(b.x,b.y,{steps:10});await p.mouse.up();const selected=await sample();assert.ok(!selected.collapsed&&selected.text&&selected.text.includes(selected.age)&&selected.direction===(backward?'backward':'forward'),JSON.stringify({selected,coords}));assert.ok(selected.clicks.length===1&&selected.clicks.every(c=>!c.control&&c.trusted),JSON.stringify(selected));assert.ok(await p.evaluate(()=>{const s=getSelection();held.active=document.activeElement;return !held.root.contains(s.anchorNode)||!held.root.contains(s.focusNode)}),'Native selection really crosses reader root');
   await p.keyboard.press('ControlOrMeta+c');await p.waitForFunction(()=>copyRecords.length>=1);assert.deepEqual(await p.evaluate(()=>copyRecords),[{trusted:true,text:selected.text}]);

   await p.evaluate(clockMode=>refresh(held.observed+(clockMode==='insertion'?600:2)),clockMode);const after=await sample();
   if(!after.collapsed&&after.text){await p.keyboard.press('ControlOrMeta+c');await p.waitForFunction(()=>copyRecords.length>=2);assert.deepEqual(await p.evaluate(()=>copyRecords),[{trusted:true,text:selected.text},{trusted:true,text:after.text}]);}
   console.log('WORK_CARD_TRUSTED_CROSS',JSON.stringify({width,layout,clockMode,backward,coords,selected,after}));assert.equal(selected.active,after.active);assert.ok(await p.evaluate(()=>held.active===document.activeElement));assert.equal(after.text,'','Changed selected age must not silently change a trusted copied passage');assert.deepEqual(req,[]);assert.deepEqual(errors,[]);return;
 }
 const initial=await p.evaluate(({mode,backward,clockMode})=>{const h=held,s=getSelection();
  let a=mode==='title'?h.title:mode==='suffix'?h.age:h.outside.firstChild,b=['zero-before','zero-insertion'].includes(mode)?h.age:mode==='outside'?h.outside.firstChild:mode==='suffix'?h.age:h.title,from=mode==='title'?2:mode==='suffix'?0:1,to=['zero-before','zero-insertion'].includes(mode)?0:mode==='outside'?Math.min(5,b.length):mode==='suffix'?b.length:12;
  if(backward)s.setBaseAndExtent(b,to,a,from);else s.setBaseAndExtent(a,from,b,to);window.savedSelection={a:s.anchorNode,f:s.focusNode,ao:s.anchorOffset,fo:s.focusOffset,direction:s.direction,text:s.toString()};return s.toString();},{mode,backward,clockMode});
 assert.ok(initial);const before=await sample();assert.ok(before.cardFocus&&before.cardSame&&!before.collapsed);
 await p.keyboard.press('ControlOrMeta+c');await p.waitForFunction(()=>copyRecords.length>=1);assert.deepEqual(await p.evaluate(()=>copyRecords),[{trusted:true,text:initial}]);

 const writes=await p.evaluate(clockMode=>{const h=held,watch=new MutationObserver(()=>{});watch.observe(h.root,{subtree:true,childList:true,characterData:true,attributes:true,attributeFilter:['title']});selectionQueries=0;refresh(h.observed+(clockMode==='insertion'?600:2));const entries=watch.takeRecords();watch.disconnect();return {queries:selectionQueries,text:entries.filter(e=>e.type==='characterData'||e.type==='childList').length,attributes:entries.filter(e=>e.type==='attributes').length};},clockMode);
 const after=await sample(),unchanged=['title','zero-before','zero-insertion','suffix','outside'].includes(mode);
 const identities=await p.evaluate(()=>{const s=getSelection(),q=savedSelection;return {anchor:s.anchorNode===q.a,focus:s.focusNode===q.f};});
 console.log('WORK_CARD_CLOCK_PASSAGE',JSON.stringify({width,layout,clockMode,backward,mode,before,after,writes,identities}));
 assert.ok(after.cardFocus&&after.cardSame);assert.ok(writes.queries<=1);
 assert.equal(before.age,clockMode==='insertion'?'2m ago':'Just now');assert.equal(after.age,clockMode==='insertion'?'12m ago':'1m ago');assert.equal(writes.queries,1);assert.equal(writes.text,2);
 if(unchanged){
  assert.equal(after.text,before.text,'Unchanged positive copied passage must remain exact');
  assert.equal(after.direction,before.direction);
  assert.deepEqual(identities,{anchor:true,focus:true});
  const delta=after.age.length-before.age.length,oldAgeEnd=before.age.length;
  const expected=before.offsets.map(n=>mode==='suffix'?n+delta:n);
  assert.deepEqual(after.offsets,expected);
  await p.keyboard.press('ControlOrMeta+c');await p.waitForFunction(()=>copyRecords.length>=2);assert.deepEqual(await p.evaluate(()=>copyRecords),[{trusted:true,text:initial},{trusted:true,text:initial}]);
 }else assert.equal(after.text,'','Changed positive selected age must retire rather than change the copied passage');
 assert.equal(after.ageSame,true);
 // Changed labels preserve the time element and only candidate changed Text
 // identity. Baseline may replace the old time Text; semantic assertions
 // above distinguish relevant loss from an allocation detail.
 assert.deepEqual(req,[]);assert.deepEqual(errors,[]);assert.deepEqual(after.clicks,[]);
});
