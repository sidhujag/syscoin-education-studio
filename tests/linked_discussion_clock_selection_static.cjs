// Exact passive linked-message presentation and accepted clock-only branch.
// Existing fictional target44/earlier43 shape; no actual message, task, service,
// operation, action activation, runtime app, or external request.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict'),{test,before,after}=require('node:test'),{chromium}=require('playwright-core');
const read=n=>fs.readFileSync(path.join(__dirname,'../portal',n),'utf8'),src=read('worklog.js'),css=read('style.css'),ui='data:text/javascript;base64,'+Buffer.from(read('ui.js')).toString('base64'),html=read('index.html').match(/<dialog id="team-task"[\s\S]*?<\/dialog>/)[0];
const cut=(a,b)=>{const i=src.indexOf(a),j=src.indexOf(b,i);assert.ok(i>=0&&j>i);return src.slice(i,j)},clockDefs=cut('const taskDateOptions=','function validReport('),branch=cut('if(mark===signature&&previous===page){','      let box=node("div","task-page")'),discussion=cut('  function discussionTitle(','  function selectedContext('),heading=cut('  function heading(','  const readingIds=');
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser.close());
for(const [width,height,scale,dir,locale] of [[320,640,2,'rtl','ar-EG'],[1180,640,1,'ltr','en-US']])for(const backward of [false,true])for(const row of ['target','earlier'])for(const mode of ['body','time-body','author-zero','time-zero',...(width===1180?['trusted-cross','time-prefix','time-suffix']:[])])test('Linked discussion passive clock '+[width,backward,row,mode].join(' '),async t=>{
 const p=await browser.newPage({viewport:{width,height},locale,offline:true,serviceWorkers:'block',reducedMotion:'reduce'});t.after(()=>p.close());const req=[],errors=[];p.on('pageerror',e=>errors.push(e.message));await p.route('**/*',r=>{req.push(r.request().url());return r.abort()});
 const cdp=await p.context().newCDPSession(p);await cdp.send('Emulation.setTimezoneOverride',{timezoneId:'UTC'});
 await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style>'+html+'</html>');
 await p.evaluate(async({ui,clockDefs,branch,discussion,heading,scale})=>{
  const {node,channelTitle,spliceSelectedText}=await import(ui),root=document.getElementById('team-task-work'),d=document.getElementById('team-task'),box=node('div','task-page');
  const at=Date.UTC(2026,11,3,1,15)/1000,previous=at-3600,m={thread:'group:7',id:44,title:'Fictional review group'},data={thread:'group:7',group:{id:7,title:'Fictional review group'},names:{eng:'Sam',owner:'Owner'},items:[{id:43,member_id:'owner',created_at:previous,body:'Earlier fictional context'},{id:44,member_id:'eng',created_at:at,body:'Test on Android'}]};
  window.actions=[];const make=Function('node','channelTitle','spliceSelectedText','root','box','m','data',clockDefs+'\n'+heading+'\n'+discussion+`
   const team=true,page={message:m,earlier:true},previous=page,mark="same",signature=mark,observed=undefined;
   let clockFormat=JSON.stringify(taskClockFormatter().resolvedOptions());
   const action=(caption,run,key,cls="task-action")=>{const b=node("button",cls,caption);b.type="button";b.dataset.workControl=key;b.onclick=()=>{actions.push(key);throw Error("Unexpected operation")};return b;};
   const display=(names,id)=>names[id]||id;
   discussion(box,data,taskClockFormatter());root.append(box);
   return ()=>{${branch}};`)(node,channelTitle,spliceSelectedText,root,box,m,data);
  d.showModal();const els=[d,...d.querySelectorAll('*')],sizes=els.map(e=>parseFloat(getComputedStyle(e).fontSize));els.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+'px');
  window.refresh=make;window.root=root;window.selectionQueries=0;const originalSelection=document.getSelection.bind(document);document.getSelection=()=>{selectionQueries++;return originalSelection()};window.copies=[];window.clicks=[];document.addEventListener('copy',e=>{copies.push({trusted:e.isTrusted,text:getSelection().toString()});e.preventDefault()},true);document.addEventListener('click',e=>{clicks.push({tag:e.target.tagName,control:!!e.target.closest('button,a,summary'),trusted:e.isTrusted});e.preventDefault()},true);
 },{ui,clockDefs,branch,discussion,heading,scale});
 assert.deepEqual(errors,[]);
 await p.locator('#team-task-close').focus();await p.keyboard.press('Tab');assert.ok(await p.locator('.task-refresh').evaluate(e=>e===document.activeElement));
 await p.evaluate(row=>{const article=row==='target'?document.querySelector('.task-target'):document.querySelector('.task-context article'),time=article.querySelector('[data-discussion-time]'),body=article.querySelector('.task-copy'),author=article.querySelector('strong');window.held={article,time,body,author,timeText:time.firstChild,bodyText:body.firstChild,authorText:author.firstChild};},row);
 const sample=()=>p.evaluate(()=>{const h=held,s=getSelection(),name=n=>n===h.timeText?'timeText':n===h.bodyText?'bodyText':n===h.authorText?'authorText':n===h.time?'time':n?.nodeName;return{text:s.toString(),collapsed:s.isCollapsed,anchor:name(s.anchorNode),focus:name(s.focusNode),offsets:[s.anchorOffset,s.focusOffset],direction:s.direction,stamp:h.time.textContent,stampSame:h.time.firstChild===h.timeText,bodySame:h.body.firstChild===h.bodyText,authorSame:h.author.firstChild===h.authorText,article:h.article.isConnected,active:document.activeElement.dataset.workControl||document.activeElement.id||document.activeElement.tagName,docFocus:document.hasFocus(),visibility:document.visibilityState,clicks:clicks.slice(),stamps:[...root.querySelectorAll('[data-discussion-time]')].map(x=>x.textContent)};});
 if(mode==='trusted-cross'){
   const coords=await p.evaluate(()=>{const h=held,coord=(n,i)=>{const q=new Range();q.setStart(n,i);q.setEnd(n,i+1);const r=q.getBoundingClientRect(),x=r.x+r.width*.22,y=r.y+r.height/2;return{x,y,hit:n.parentElement.contains(document.elementFromPoint(x,y))};};return [coord(h.timeText,0),coord(h.bodyText,8)];});
   assert.ok(coords.every(x=>x.hit),JSON.stringify({row,coords}));const a=coords[backward?1:0],b=coords[backward?0:1];await p.mouse.move(a.x,a.y);await p.mouse.down();await p.mouse.move(b.x,b.y,{steps:10});await p.mouse.up();
 }else await p.evaluate(({mode,backward})=>{const h=held,s=getSelection();let a,b,from,to;if(mode==='body'){a=b=h.bodyText;from=2;to=8;}else if(mode==='time-body'){a=h.timeText;b=h.bodyText;from=0;to=8;}else if(mode==='author-zero'){a=h.authorText;b=h.timeText;from=1;to=0;}else if(mode==='time-prefix'||mode==='time-suffix'){
   const old=h.timeText.data,next=new Date(Number(h.time.dataset.discussionTime)*1000).toLocaleString(undefined,{timeZone:'America/New_York'});let first=0,last=old.length,nextEnd=next.length;
   while(first<last&&first<nextEnd&&old[first]===next[first])first++;
   while(last>first&&nextEnd>first&&old[last-1]===next[nextEnd-1]){last--;nextEnd--;}
   a=b=h.timeText;from=mode==='time-prefix'?0:last;to=mode==='time-prefix'?first:old.length;if(to<=from)throw Error('No positive unchanged timestamp substring');
 }else{a=h.timeText;b=h.bodyText;from=a.length;to=8;}if(backward)s.setBaseAndExtent(b,to,a,from);else s.setBaseAndExtent(a,from,b,to);},{mode,backward});
 const initial=await sample();await p.evaluate(()=>{const s=getSelection();window.savedRange={a:s.anchorNode,f:s.focusNode};});assert.ok(initial.docFocus&&initial.visibility==='visible'&&!initial.collapsed&&initial.text&&initial.clicks.every(x=>!x.control));assert.equal(initial.direction,backward?'backward':'forward');
 if(mode==='trusted-cross')assert.ok(initial.text.includes(initial.stamp),JSON.stringify(initial));
 await p.keyboard.press('ControlOrMeta+c');await p.waitForFunction(()=>copies.length>=1);assert.deepEqual(await p.evaluate(()=>copies),[{trusted:true,text:initial.text}]);
 await cdp.send('Emulation.setTimezoneOverride',{timezoneId:''});await cdp.send('Emulation.setTimezoneOverride',{timezoneId:'America/New_York'});
 const writes=await p.evaluate(()=>{const observer=new MutationObserver(()=>{});observer.observe(root,{subtree:true,characterData:true,childList:true});selectionQueries=0;refresh();const changes=observer.takeRecords();observer.disconnect();return {queries:selectionQueries,text:changes.length};});
 await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
 const after=await sample(),identities=await p.evaluate(()=>{const s=getSelection();return {anchor:s.anchorNode===savedRange.a,focus:s.focusNode===savedRange.f};});assert.ok(after.article&&after.bodySame&&after.authorSame&&after.active===initial.active);assert.notEqual(after.stamp,initial.stamp);assert.ok(after.stamps.every((x,i)=>x!==initial.stamps[i]));
 const paint=await p.screenshot({scale:'css',animations:'disabled',caret:'hide'});assert.ok(paint.length>0);assert.deepEqual(await sample(),after);
 console.log('LINKED_DISCUSSION_SELECTION',JSON.stringify({width,height,scale,dir,locale,backward,row,mode,initial,after,writes,identities,paintBytes:paint.length}));
 assert.ok(writes.queries<=1);assert.equal(writes.text,2);
 if(mode==='time-body'||mode==='trusted-cross')assert.equal(after.text,'','Changed linked timestamp contribution retires the whole copied passage');
 else{
  assert.equal(after.text,initial.text,'Unchanged positive linked reading must remain exact');
  assert.equal(after.direction,initial.direction);assert.deepEqual(identities,{anchor:true,focus:true});
  const delta=after.stamp.length-initial.stamp.length,expected=initial.offsets.map((n,i)=>mode==='time-suffix'||mode==='time-zero'&&(backward?i===1:i===0)?n+delta:n);
  assert.deepEqual(after.offsets,expected);
  await p.keyboard.press('ControlOrMeta+c');await p.waitForFunction(()=>copies.length>=2);assert.deepEqual(await p.evaluate(()=>copies),[{trusted:true,text:initial.text},{trusted:true,text:initial.text}]);
 }
 const replay=await p.evaluate(()=>{const observer=new MutationObserver(()=>{});observer.observe(root,{subtree:true,characterData:true,childList:true});selectionQueries=0;refresh();const changes=observer.takeRecords();observer.disconnect();return {queries:selectionQueries,text:changes.length};});
 assert.deepEqual(replay,{queries:0,text:0});assert.deepEqual(await sample(),after);
 assert.deepEqual(await p.evaluate(()=>actions),[]);assert.deepEqual(errors,[]);assert.deepEqual(req,[]);
});
