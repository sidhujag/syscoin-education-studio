const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {test,before,after}=require('node:test'),{chromium}=require('playwright-core');
const portal=path.join(__dirname,'../portal'),read=n=>fs.readFileSync(path.join(portal,n),'utf8');
const css=['style.css','call-media.css','stage.css'].map(read).join('\n'),markup=read('index.html').match(/<dialog id="detail"[\s\S]*?<\/dialog>/)[0];
const data=s=>'data:text/javascript;base64,'+Buffer.from(s).toString('base64');
const ui=data(read('ui.js')),stage=data(read('stage.js').replace('"./ui.js"',JSON.stringify(ui)));
const media=read('call-media.js'),body=media.slice(media.indexOf('  const panel=node("div"),visual=node("div"),stageHost=node("div"),controls=node("div");'),media.indexOf('  const more=button("call-more","");'));
const icons=media.slice(media.indexOf('const symbols='),media.indexOf('export function callMedia(')).replace('export function callButton','function callButton');
assert.ok(body.includes('visual.append(room,preview,stageHost);')&&body.includes('tools.before(feedback,panel,controls)')&&icons.includes('el.replaceChildren(svg,node("span","sr",name))'));
const cleanup=media.match(/paneObserver\.disconnect\(\);[\s\S]*?bar\.classList\.remove\("call-pane-wide"\);/)?.[0];
assert.ok(cleanup,'Actual call owner pane observer cleanup');
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(()=>browser.close());
for(const [width,height,scale,cam] of [[320,118,3,false],[320,180,3,false],[568,180,3,false],[320,180,3,true],[568,180,3,true],[760,230,3,true],[320,640,1,false],[1180,640,1,true]])for(const dir of ['ltr','rtl'])test('Screen failure reader '+[width,height,scale,cam,dir].join(' '),async t=>{
 const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:'block',reducedMotion:'reduce'}); t.after(()=>p.close());
 const requests=[],errors=[];p.on('pageerror',e=>errors.push(e.message));await p.route('**/*',r=>{requests.push(r.request().url());return r.abort();});
 await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style>'+markup+'</html>');
 await p.evaluate(async({stage,ui,body,icons,scale,cam})=>{
  const {createStage}=await import(stage),{$,node,pathIcon}=await import(ui),button=(id,txt)=>{const e=node('button','',txt);e.id=id;return e;};
  const callButton=Function('node','pathIcon',icons+';return callButton;')(node,pathIcon);
  // Actual call shell construction from callMedia; no device, stream, call or network.
  Function('node','button','$','call',body)(node,button,$,{avatar:false});
  const d=$('detail'),b=$('call-bar'),host=$('call-presentation');
  if(!b.hidden||b.getBoundingClientRect().width!==0)throw Error('The actual call bar must start closed');
  d.showModal(); b.hidden=false;b.classList.add('live');$('mute').hidden=$('hangup').hidden=false;$('call-screen').hidden=true;
  $('call-status').textContent='In call';$('person').textContent='Fictional peer';$('chat').hidden=false;$('draft').value='Fictional unsent draft';
  if(cam){const room=document.querySelector('.call-room');room.hidden=false;const c=document.createElement('canvas');c.width=1280;c.height=720;c.setAttribute('aria-label','Fictional peer’s portrait (audio only)');room.append(c,node('span','portrait-audio','Portrait · audio only'));}
  const more=button('call-more','');$('hangup').before(more);callButton(more,'More call options','more');callButton($('mute'),'Mute','mic');callButton($('hangup'),'End call','end');
  window.syntheticReads=[];
  window.fetch=async function(url){syntheticReads.push(String(url));throw Error('Synthetic local clip refusal');};
  window.player=createStage(host,{controls:$('call-controls'),name:'Fictional peer',onChange(){},readScreen(){throw Error('unexpected live read');}});
  player.offer({clip:'fictional-missing'});
  window.fixtureScale=scale;
 },{stage,ui,body,icons,scale,cam});
 await p.locator('.stage-retry').waitFor();
 await p.evaluate(()=>{
  const els=[...document.querySelectorAll('#detail,#detail *')].filter(e=>e instanceof HTMLElement);
  const initial=els.map(e=>parseFloat(getComputedStyle(e).fontSize));
  els.forEach((e,i)=>e.style.fontSize=initial[i]*fixtureScale+'px');
 });
 await p.evaluate(()=>{window.wheels=[];document.querySelector('#call-bar').addEventListener('wheel',e=>wheels.push([e.isTrusted,e.deltaY]),{capture:true,passive:true});});
 const settle=()=>p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
 await settle();
 const pane=await p.evaluate(()=>{const b=document.querySelector('#call-bar'),r=b.getBoundingClientRect();return {width:r.width,height:r.height,wide:b.classList.contains('call-pane-wide')};});
 console.log('STAGE_PANE_OPEN',JSON.stringify({width,height,scale,cam,dir,pane}));
 assert.equal(pane.wide,pane.width>=541,'The actual opened bar uses its current physical width');
 const sample=()=>p.evaluate(()=>{
  const bar=document.querySelector('#call-bar'),host=document.querySelector('#call-presentation'),visual=document.querySelector('#call-visual');
  const rect=e=>{const r=e.getBoundingClientRect(),s=getComputedStyle(e);return {x:r.x,y:r.y,top:r.top,bottom:r.bottom,w:r.width,h:r.height,client:e.clientHeight,scroll:e.scrollHeight,offset:e.scrollTop,overflow:s.overflowY,font:s.fontSize,line:s.lineHeight,cap:s.maxHeight};};
  const stats=[...host.querySelectorAll('.stage-notice,.stage-retry')].map(e=>{
   const text=e.firstChild,out=[];
   for(const m of text.data.matchAll(/\S/gu)){
    const range=new Range();range.setStart(text,m.index);range.setEnd(text,m.index+m[0].length);
    const r=range.getBoundingClientRect(),x=r.x+r.width/2,y=r.y+r.height/2;
    // Hit through every clipping ancestor in the actual physical viewport.
    const visible=r.width>0&&r.height>0&&r.top>=-.5&&r.bottom<=innerHeight+.5&&r.left>=-.5&&r.right<=innerWidth+.5&&
      [r.top+.5,y,r.bottom-.5].every(ink=>e.contains(document.elementFromPoint(x,ink)));
    out.push({key:m.index,visible,y,height:r.height});
   }
   return {label:e.textContent,ink:out};
  });
  return {bar:rect(bar),host:rect(host),visual:rect(visual),stats,chat:rect(document.querySelector('#chat')),main:rect(document.querySelector('#chat-main'))};
 });
 const initial=await sample(),seen=initial.stats.map(s=>new Set(s.ink.filter(x=>x.visible).map(x=>x.key)));
 let current=initial;
 for(let i=0;i<50;i++){
  const targetIndex=seen.findIndex((s,j)=>s.size<current.stats[j].ink.length);
  if(targetIndex<0)break;
  const target=current.stats[targetIndex].ink.find(x=>!seen[targetIndex].has(x.key));
  const b=current.bar,h=current.host,v=current.visual;
  const hostScroll=h.scroll>h.client+1&&Math.min(h.bottom,b.bottom, height)>Math.max(h.top,b.top,0)+2;
  const ht=Math.max(b.top,h.top,0),hb=Math.min(b.bottom,h.bottom,height),mid=hostScroll?(ht+hb)/2:(Math.max(b.top,0)+Math.min(b.bottom,height))/2;
  const delta=Math.round(target.y-mid);
  if(!delta)break;
  const left=hostScroll?h.x+h.w/2:b.x+4;
  await p.mouse.move(left,mid);await p.mouse.wheel(0,delta);
  try{await p.waitForFunction(([oldBar,oldHost])=>Math.abs(document.querySelector('#call-bar').scrollTop-oldBar)>.5||Math.abs(document.querySelector('#call-presentation').scrollTop-oldHost)>.5,[b.offset,h.offset],{timeout:1000});}catch{break;}
  await settle();current=await sample();
  current.stats.forEach((s,j)=>s.ink.filter(x=>x.visible).forEach(x=>seen[j].add(x.key)));
 }
 const counts=seen.map((s,i)=>({label:current.stats[i].label,seen:s.size,total:current.stats[i].ink.length}));
 const retry=p.locator('.stage-retry');await retry.focus();await p.keyboard.press('Tab');await p.keyboard.press('Shift+Tab');
 const focus=await retry.evaluate(e=>{const r=e.getBoundingClientRect();return {focus:e===document.activeElement,keyboard:e.matches(':focus-visible'),hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))};});
 let draft=null;
 if(width<=540&&height<=180&&scale===3){
  // The exact recovery action must leave a keyboard route to the existing
  // composer, even when only one enlarged reader line fits the workspace.
  for(let step=0;step<12;step++){
   if(await p.locator('#draft').evaluate(e=>e===document.activeElement))break;
   await p.keyboard.press('Tab');
  }
  draft=await p.locator('#draft').evaluate(e=>{
   const r=e.getBoundingClientRect(),y=Math.min(innerHeight-1,Math.max(1,r.y+r.height/2));
   return {focus:e===document.activeElement,hit:e.contains(document.elementFromPoint(r.x+r.width/2,y)),value:e.value,main:document.querySelector('#chat-main').scrollTop};
  });
 }
 const logs=await p.evaluate(()=>({reads:syntheticReads,wheels}));
 console.log('STAGE_FAILURE_READER',JSON.stringify({width,height,scale,cam,dir,initial,tail:current,counts,focus,draft,wheels:logs.wheels}));
 assert.deepEqual(logs.reads,['/clips/fictional-missing.webm']);assert.deepEqual(requests,[]);assert.deepEqual(errors,[]);
 assert.ok(logs.wheels.every(([trusted])=>trusted));
 assert.deepEqual(counts.map(x=>x.label),["Fictional peer’s screen is unavailable.","Retry screen"]);
 assert.ok(counts.every(x=>x.total>0&&x.seen===x.total),JSON.stringify(counts));
 assert.ok(focus.focus&&focus.keyboard&&focus.hit,JSON.stringify(focus));
 if(draft)assert.ok(draft.focus&&draft.hit&&draft.value==='Fictional unsent draft',JSON.stringify(draft));
});

test('Call pane observer follows actual opening, width changes and retirement',async t=>{
 const p=await browser.newPage({viewport:{width:320,height:340},offline:true,serviceWorkers:'block',reducedMotion:'reduce'});
 t.after(()=>p.close());const errors=[],requests=[];p.on('pageerror',e=>errors.push(e.message));await p.route('**/*',r=>{requests.push(r.request().url());return r.abort();});
 await p.setContent('<!doctype html><html><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style>'+markup+'</html>');
 await p.evaluate(async({ui,body,cleanup})=>{
  const {$,node}=await import(ui),button=(id,txt)=>{const e=node('button','',txt);e.id=id;return e;};
  window.retirePane=Function('node','button','$','call',body+'\nreturn ()=>{'+cleanup+'};')(node,button,$,{avatar:false});
  const d=$('detail'),b=$('call-bar');if(!b.hidden||b.getBoundingClientRect().width!==0)throw Error('Call starts closed');
  d.showModal();b.hidden=false;b.classList.add('live');$('mute').hidden=$('hangup').hidden=false;$('call-screen').hidden=true;$('chat').hidden=false;
  $('call-status').textContent='In call';$('person').textContent='Fictional peer';
 },{ui,body,cleanup});
 const sample=()=>p.evaluate(()=>{const b=document.querySelector('#call-bar'),r=b.getBoundingClientRect();return {width:r.width,wide:b.classList.contains('call-pane-wide')};});
 const settle=()=>p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
 await settle();const narrow=await sample();assert.ok(narrow.width<541&&!narrow.wide,JSON.stringify(narrow));
 await p.setViewportSize({width:1180,height:340});
 await p.waitForFunction(()=>document.querySelector('#call-bar').classList.contains('call-pane-wide'));
 const wide=await sample();assert.ok(wide.width>=541&&wide.wide,JSON.stringify(wide));
 await p.setViewportSize({width:320,height:340});
 await p.waitForFunction(()=>!document.querySelector('#call-bar').classList.contains('call-pane-wide'));await settle();
 // A second native observer sees the same newly wide bar in one delivery.
 // It executes the actual owner teardown before the next animation frame.
 await p.evaluate(()=>{
  const b=document.querySelector('#call-bar');
  window.paneRetiredDone=false;
  window.paneRetired=new Promise(resolve=>{
   const witness=new ResizeObserver(()=>{
    if(b.getBoundingClientRect().width<541)return;
    witness.disconnect();window.retirePane();window.paneRetiredDone=true;resolve();
   });
   witness.observe(b,{box:'border-box'});
  });
 });
 await p.setViewportSize({width:1180,height:340});await p.waitForFunction(()=>window.paneRetiredDone);
 await settle();const retired=await sample();
 assert.ok(retired.width>=541&&!retired.wide,JSON.stringify(retired));
 console.log('STAGE_PANE_LIFETIME',JSON.stringify({narrow,wide,retired,errors}));
 assert.deepEqual(errors,[]);assert.deepEqual(requests,[]);
});
