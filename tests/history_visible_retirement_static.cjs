// Detached ordinary History presentation only. No application bootstrap, activation or requests.
// Existing current History page limit: 6 + five 12-row expansions = 66, within 128-row producer page.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict'),{test,before,after}=require('node:test'),{chromium,webkit}=require('playwright-core');
const read=n=>fs.readFileSync(path.join(__dirname,'../portal',n),'utf8'),app=read('app.js'),css=read('style.css'),ui='data:text/javascript;base64,'+Buffer.from(read('ui.js')).toString('base64'),markup=read('index.html').match(/<dialog id="chat-history"[\s\S]*?<\/dialog>/)[0];
const extract=(a,b)=>{const i=app.indexOf(a),j=app.indexOf(b,i);assert.ok(i>=0&&j>i);return app.slice(i,j)};
const draw=extract('function historyReadingGuard(list){','\nfor(const b of $("chat-filter").children)'),capture=extract('function captureHistoryFocus(){','function historyFailed(){'),filter=extract('let historyFilterRead;',"// Only this page's exact Work visit");
const useWebKit=process.env.STUDIO_STATIC_WEBKIT==='1';
let browser;before(async()=>browser=await (useWebKit?webkit:chromium).launch(useWebKit?{}:{executablePath:process.env.CHROME_PATH}));after(()=>browser.close());
for(const [width,height,scale,dir,forcedColors] of [[320,400,2,'rtl','active'],[1180,760,1,'ltr','none']])for(const mode of ['survivor','retired','contraction','changed'])for(const backward of [false,true])for(const passage of ['survivor','retired',...(['retired','contraction'].includes(mode)?['across-survivors','across-retired']:[])])for(const parked of (passage.startsWith('across-')?[false]:[false,true]))test([width,mode,backward,passage,parked].join(' '),async t=>{
 const engine=browser.browserType().name(),copyCoverage=engine==='chromium'?'trusted-copy-event':'native-Range-string-only';
 assert.ok(engine==='chromium'||engine==='webkit');
 const p=await browser.newPage({viewport:{width,height},forcedColors,offline:true,serviceWorkers:'block',reducedMotion:'reduce'});t.after(()=>p.close());const errors=[],requests=[];p.on('pageerror',e=>errors.push(e.message));await p.route('**/*',r=>{requests.push(r.request().url());return r.abort()});
 await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width"><style>'+css+'</style>'+markup+'</html>');
 await p.evaluate(async({ui,draw,capture,filter,scale})=>{
  const u=await import(ui),$=id=>document.getElementById(id),d=$('chat-history'),list=$('conversations');
  $('history-close').textContent='Back to Team';$('new-group').hidden=true;
  window.actions=[];document.addEventListener('click',e=>{actions.push(e.target.tagName);e.preventDefault()},true);
  window.copyRecords=[];document.addEventListener('copy',e=>{copyRecords.push({trusted:e.isTrusted,text:getSelection().toString()});e.preventDefault()},true);
  const sizes=[d,...d.querySelectorAll('*')].map(e=>[e,getComputedStyle(e).fontSize]);
  if(scale!==1){ const style=document.createElement('style');style.textContent='#chat-history{font-size:'+parseFloat(sizes[0][1])*scale+'px!important} #conversations .lineitem{font-size:'+14*scale+'px!important} #conversations .lineitem small{font-size:'+12*scale+'px!important}';document.head.append(style); }
  window.counts={elements:0,rows:0};const node=(tag,cls,value)=>{counts.elements++;if(tag==='div'&&cls==='lineitem')counts.rows++;return u.node(tag,cls,value)};
  const build=Function('$','node','channelDisambiguators','channelTitle','authoredDisplayName','identitySuffixes','line','selectableButton',`
   const historyRowMarks=new WeakMap();let historyProjection,briefing=null,view="history",chatPage=1,projectPage=1,maxChats=66,chatKind="",filterRemote=false,revealChats=false,focusHistory=null,returnHistory;
   const historyOpen=()=>true,coordinatorId=()=>"fictional",roster=new Map(),threadTitle=row=>row.title,elapsed=()=>"Now";
   const text=(id,v)=>$(id).textContent=v;
   const conversation=()=>null,switchReason=()=>{throw Error('unexpected operation')},canLeaveChat=switchReason,closeHistory=switchReason,showConversation=switchReason,chat={focusComposer:switchReason,markPrivate:switchReason};
   ${capture}\n${filter}\n${draw}\nreturn threads=>drawBriefing({items:[],threads,more_threads:false});`);
  window.render=build($,node,u.channelDisambiguators,u.channelTitle,u.authoredDisplayName,u.identitySuffixes,u.line,u.selectableButton);
  window.items=Array.from({length:66},(_,i)=>({thread:'group:'+(66-i),title:'Reference group '+(66-i),preview:'Ordinary reading '+(66-i),created_at:1800000000,revision:1,unread:0,stale:false,archived:false,concluded:false}));
  render(items);d.showModal();window.old=[...list.children];window.changes=[];new MutationObserver(es=>changes.push(...es.map(e=>({add:[...e.addedNodes].filter(n=>n.nodeType===1).length,remove:[...e.removedNodes].filter(n=>n.nodeType===1).length})))).observe(list,{childList:true});
 },{ui,draw,capture,filter,scale});
 const idx=mode==='survivor'||mode==='changed'?20:65;
 await p.locator('#conversations>.lineitem').nth(idx-1).focus();await p.keyboard.press('Tab');
 assert.equal(await p.evaluate(()=>document.activeElement.dataset.thread),'group:'+(66-idx));
 let settledPark=null;
 if(parked){
  const point=await p.evaluate(()=>{
   const d=document.getElementById('chat-history'),r=d.getBoundingClientRect(),x=Math.round(r.x+r.width/2),y=Math.round(r.y+r.height/2),before=d.scrollTop,focused=document.activeElement;
   const motion=window.parkMotion={wheel:null,end:null};
   d.addEventListener('wheel',e=>{if(e.isTrusted&&e.deltaY<0&&d.contains(e.target))motion.wheel={trusted:true,delta:e.deltaY};},{capture:true,passive:true});
   d.addEventListener('scrollend',e=>{if(motion.wheel&&e.target===d&&e.isTrusted&&d.scrollTop<before)motion.end={trusted:true,offset:d.scrollTop,focus:document.activeElement===focused};});
   return {x,y,before,hit:d.contains(document.elementFromPoint(x,y))};
  });
  assert.ok(point.hit);
  await p.mouse.move(point.x,point.y);await p.mouse.wheel(0,-500);
  await p.waitForFunction(()=>{const d=document.getElementById('chat-history'),m=parkMotion;return m.wheel?.trusted&&m.end?.trusted&&m.end.focus&&d.scrollTop===m.end.offset;},null,{timeout:5000});
  settledPark=await p.evaluate(async()=>{
   const d=document.getElementById('chat-history'),focused=document.activeElement,samples=[];
   for(let i=0;i<2;i++){await new Promise(requestAnimationFrame);samples.push({offset:d.scrollTop,focus:document.activeElement===focused});}
   return {...parkMotion,samples,focus:focused.dataset.thread};
  });
  assert.ok(settledPark.wheel?.trusted&&settledPark.end?.trusted&&settledPark.end.offset<point.before&&settledPark.end.focus);
  assert.equal(settledPark.focus,'group:'+(66-idx));
  assert.deepEqual(settledPark.samples,[{offset:settledPark.end.offset,focus:true},{offset:settledPark.end.offset,focus:true}]);
 }
 const initial=await p.evaluate(({idx,passage,backward})=>{
  const d=document.getElementById('chat-history'),s=getSelection(),start=old[passage==='survivor'||passage==='across-survivors'?19:passage==='across-retired'?64:65].querySelector('strong bdi').firstChild,end=passage==='across-survivors'?old[20].querySelector('strong bdi').firstChild:passage==='across-retired'?old[65].querySelector('strong bdi').firstChild:start;
  if(backward)s.setBaseAndExtent(end,end.length-1,start,2);else s.setBaseAndExtent(start,2,end,end.length-1);
  const a=document.activeElement,r=a.getBoundingClientRect(),b=d.getBoundingClientRect();window.saved={a:s.anchorNode,f:s.focusNode,ao:s.anchorOffset,fo:s.focusOffset,dir:s.direction,text:s.toString(),focus:a,scroll:d.scrollTop,counts:{...counts}};changes.length=0;
  return {focus:a.dataset.thread,selection:s.toString(),dir:s.direction,rangeExact:s.rangeCount===1&&!s.isCollapsed&&s.anchorNode===(backward?end:start)&&s.focusNode===(backward?start:end)&&s.anchorOffset===(backward?end.length-1:2)&&s.focusOffset===(backward?2:end.length-1),scroll:d.scrollTop,visible:r.top>=b.top&&r.bottom<=b.bottom,rect:[r.top,r.bottom],bounds:[b.top,b.bottom]};
 },{idx,passage,backward});assert.ok(initial.selection&&initial.rangeExact&&initial.focus==='group:'+(66-idx));
 assert.equal(initial.dir,backward?'backward':'forward');
 if(parked)assert.equal(initial.scroll,settledPark.end.offset);
 // The WebKit host has demonstrated native Range selection, but its keyboard
 // copy shortcut emits no trusted copy event. Do not issue it or claim that
 // clipboard coverage there. Chromium retains its strict intercepted event.
 if(engine==='chromium'){
  await p.keyboard.press('ControlOrMeta+c');await p.waitForFunction(()=>copyRecords.length>=1,null,{timeout:3000});
  assert.deepEqual(await p.evaluate(()=>copyRecords),[{trusted:true,text:initial.selection}]);
 }
 const result=await p.evaluate(mode=>{const d=document.getElementById('chat-history'),l=document.getElementById('conversations'),n={...items[0],thread:'group:67',title:'Reference group 67',preview:'New ordinary reading',unread:1};window.next=mode==='contraction'?items.slice(0,-1):mode==='changed'?items.map((r,i)=>i===20?{...r,preview:'Changed ordinary reading',unread:1}:r):[n,...items];render(next);const s=getSelection(),f=document.activeElement;
 return {rows:counts.rows-saved.counts.rows,elements:counts.elements-saved.counts.elements,retained:old.filter(x=>x.isConnected).length,order:[...l.children].map(x=>x.dataset.thread),focus:f.dataset.thread||f.id||f.textContent,exactFocus:f===saved.focus,selection:s.toString(),selectionExact:s.anchorNode===saved.a&&s.focusNode===saved.f&&s.anchorOffset===saved.ao&&s.focusOffset===saved.fo&&s.direction===saved.dir,scroll:d.scrollTop,removed:!old[65].isConnected,filter:f===document.querySelector('#chat-filter [aria-pressed=true]'),connected:saved.a.isConnected,filterVisible:(()=>{const q=document.querySelector('#chat-filter [aria-pressed=true]').getBoundingClientRect(),b=d.getBoundingClientRect();return q.top>=b.top&&q.bottom<=b.bottom})()};},mode);
 result.mutations=await p.evaluate(()=>changes.slice());console.log('CAP_NATIVE',JSON.stringify({engine,copyCoverage,width,mode,backward,passage,parked,settledPark,initial,result}));
 const retiring=mode==='retired'||mode==='contraction';
 assert.deepEqual(result.order,mode==='contraction'?Array.from({length:65},(_,i)=>'group:'+(66-i)):mode==='changed'?Array.from({length:66},(_,i)=>'group:'+(66-i)):Array.from({length:66},(_,i)=>'group:'+(67-i)));
 assert.ok(result.removed);
 const expectedRows=mode==='contraction'?0:mode==='changed'?66:1;
 assert.equal(result.rows,expectedRows);assert.equal(result.elements,expectedRows*6);
 assert.equal(result.retained,mode==='changed'?0:65);assert.equal(result.exactFocus,mode==='survivor');assert.equal(result.filter,retiring);
 if(!retiring)assert.equal(result.focus,'group:46');
 if(retiring){if(parked)assert.equal(result.scroll,initial.scroll);else assert.ok(result.filterVisible);}
 if((passage==='survivor'||passage==='across-survivors')&&mode!=='changed'){
  assert.ok(result.selectionExact);assert.equal(result.selection,initial.selection);
  if(engine==='chromium'){await p.keyboard.press('ControlOrMeta+c');await p.waitForFunction(()=>copyRecords.length>=2,null,{timeout:3000});assert.deepEqual(await p.evaluate(()=>copyRecords),[{trusted:true,text:initial.selection},{trusted:true,text:initial.selection}]);}
 }else assert.equal(result.selection,'');
 const replay=await p.evaluate(()=>{const l=document.getElementById('conversations'),rows=[...l.children],before={...counts},focused=document.activeElement,s=getSelection(),a=s.anchorNode,f=s.focusNode,ao=s.anchorOffset,fo=s.focusOffset,copy=s.toString(),direction=s.direction;changes.length=0;render(structuredClone(next));return {same:rows.every((r,i)=>r===l.children[i]),counts:JSON.stringify(counts)===JSON.stringify(before),focus:document.activeElement===focused,selection:s.anchorNode===a&&s.focusNode===f&&s.anchorOffset===ao&&s.focusOffset===fo&&s.toString()===copy&&s.direction===direction};});
 assert.deepEqual(replay,{same:true,counts:true,focus:true,selection:true});
 if(engine==='webkit')assert.deepEqual(await p.evaluate(()=>copyRecords),[]);
 assert.deepEqual(errors,[]);assert.deepEqual(requests,[]);assert.deepEqual(await p.evaluate(()=>actions),[]);
});
