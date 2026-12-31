// Detached fictional participant pane focus handoff; no live workspace or operations.
const withReaderClientLeft=require("./support/reader_client_left.cjs");
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict'),{test,before,after}=require('node:test'),{chromium,webkit}=require('playwright-core');
const portal=path.resolve(__dirname,'../portal'),read=f=>fs.readFileSync(path.join(portal,f),'utf8'),source=process.env.STUDIO_PARTICIPANT_HANDOFF_PARENT?fs.readFileSync(process.env.STUDIO_PARTICIPANT_HANDOFF_PARENT,'utf8'):read('participants.js'),css=read('style.css')+'\n'+read('participants.css');
const extract=(s,a,b)=>{const i=s.indexOf(a),j=s.indexOf(b,i);assert.ok(i>=0&&j>i);return s.slice(i,j).replace(/^export /,'')};
const placement=withReaderClientLeft(read('ui.js'),extract(read('ui.js'),'export function elementPlacement(target){','\n}\n')+'\n}');
assert.ok(placement.startsWith('function elementPlacement(target){')&&!placement.includes('\nexport '));
const reader=extract(read('ui.js'),'export function watchReaderScroll(','// A current native text selection');
const navigation=extract(source,'function focusNavigation(','function showMenu(');
const layoutSource=extract(source,'function layout(event)','function memberButton(');
const W=process.env.STUDIO_STATIC_WEBKIT==='1';let browser;
before(async()=>browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
const cases=[];
for(const width of [820,1024,568])for(const scale of [1,2])for(const dir of ['ltr','rtl'])cases.push([width,180,scale,dir,'stationary']);
for(const dir of ['ltr','rtl']){cases.push([820,640,1,dir,'ordinary']);cases.push([1024,180,2,dir,'stale fit']);}
for(const width of [820,568])for(const dir of ['ltr','rtl'])for(const mode of ['raw feed','raw return','wheel feed','wheel return','wheel page','newer','passive'])cases.push([width,180,2,dir,mode]);
for(const [width,height,scale,dir,mode] of cases)test('Participant detail breakpoint owns exact reader '+[width,height,scale,dir,mode].join(' '),async t=>{
 const p=await browser.newPage({viewport:{width:1180,height},offline:true,serviceWorkers:'block'});let requests=0;t.after(()=>p.close());await p.route('**/*',r=>{requests++;return r.abort()});
 const filler='Fictional ordinary paragraph with several words for reading and layout. '.repeat(5);
 const post=(i)=>'<article class="ph-post"><span class="ph-face">R</span><div class="ph-message"><div class="ph-meta"><button class="ph-author" id="author-'+i+'">Reader</button></div><p class="ph-body" dir="auto">'+filler+'</p></div></article>';
 await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><main class="shell"><section id="participant-home"><div class="ph-space"><aside class="ph-sidebar"><div class="ph-identity"><div class="ph-text"><strong>Reader</strong></div></div><div class="ph-list"><button class="ph-nav">Channel</button></div></aside><div class="ph-main"><div class="ph-panel ph-chat"><div class="ph-head"><button class="ph-mobile">Workspace</button><div class="ph-heading"><h2 id="ph-current">Fictional channel</h2></div></div><div class="ph-feed">'+Array.from({length:7},(_,i)=>post(i)).join('')+'</div></div></div><div class="ph-side"><div class="ph-panel"><div class="ph-head"><button class="ph-control">Back</button><div class="ph-heading"><h2>Fictional profile</h2></div></div><div class="ph-content"><p>'+filler.repeat(2)+'</p></div></div></div></div></section></main></html>');
 await p.evaluate(({scale,placement,navigation,layoutSource,reader})=>{
   const root=document.querySelector('#participant-home'),ns=[root,...root.querySelectorAll('*')],sizes=ns.map(e=>parseFloat(getComputedStyle(e).fontSize));if(scale>1)ns.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+'px');
   new Function(`
      const root=document.querySelector('#participant-home'),space=root.firstElementChild,
        sidebar=document.querySelector('.ph-sidebar'),base=document.querySelector('.ph-main'),side=document.querySelector('.ph-side'),
        compact=matchMedia('(max-width: 750px)'),detailOnly=matchMedia('(max-width: 1030px)');
      const overview={},main={el:base.firstChild,update:()=>{}},detail={el:side.firstChild,update:()=>{}},stack=[],pendingFeeds=new WeakMap();
      let menu=false,activeBox=null;
      const rememberPosition=()=>null,retiringMobile=()=>false,checkPreview=()=>{},directory=()=>{},watchInfoReaders=()=>{},watchComposers=()=>{},followPendingFeed=()=>false;
      ${placement}\n${reader}\n${navigation}\n${layoutSource}
      const geo=e=>{const r=e.getBoundingClientRect(),a=elementPlacement(e);return {focus:e===document.activeElement,full:a?.full,visible:a?.visible,hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),top:r.top,bottom:r.bottom,width:r.width,y:scrollY,feed:base.querySelector('.ph-feed').scrollTop}};
      window.geo=geo;window.trace=[];window.ends=[];window.wheels=[];window.reveals=[];window.passiveLayout=()=>layout();
      const original=Element.prototype.scrollIntoView;
      Element.prototype.scrollIntoView=function(options){if(side.contains(this))reveals.push(options);return original.call(this,options);};
      root.addEventListener('focusin',()=>{if(typeof mainHandoffParked!=='undefined')mainHandoffParked=null;});
      if(typeof watchMainHandoff==='function')mainHandoffMotion=watchMainHandoff();
      if(typeof mainHandoffScrollEnd==='function'){
        root.addEventListener('scrollend',mainHandoffScrollEnd,{capture:true,passive:true});
        document.addEventListener('scrollend',mainHandoffScrollEnd);
      }
      window.addEventListener('wheel',e=>{if(e.isTrusted)wheels.push(e.deltaY)},{capture:true,passive:true});
      document.addEventListener('scrollend',e=>{if(e.isTrusted)ends.push({target:e.target===document?'page':e.target.className,y:scrollY,feed:base.querySelector('.ph-feed').scrollTop})},true);
      function traceCall(kind,fn,event){
        window.trace.push({phase:'before callback',kind,prior:geo(document.activeElement),title:geo(side.querySelector('h2'))});
        fn(event);window.trace.push({phase:'after callback',kind,target:geo(side.querySelector('h2'))});
      }
      compact.addEventListener('change',e=>traceCall('compact',layout,e));
      detailOnly.addEventListener('change',e=>traceCall('detail',handoffDetailFocus,e));
   `)();
 },{scale,placement,navigation,layoutSource,reader});
 const control=p.locator('#author-3');await p.locator('#author-2').focus();await p.keyboard.press('Tab');await control.evaluate(e=>e.scrollIntoView({block:'center',inline:'nearest',behavior:'instant'}));
 await p.waitForTimeout(100);
 const before=await control.evaluate(e=>geo(e)),beforeTitle=await p.locator('.ph-side h2').evaluate(e=>geo(e));
 assert.ok(before.focus&&before.full&&before.hit,JSON.stringify({before,beforeTitle}));
 async function settle(){await p.waitForTimeout(160)}
 if(mode.includes('feed')||mode==='raw return'||mode==='wheel return'||mode==='passive'||mode==='stale fit'){
   const original=await p.evaluate(()=>ends.length);
   if(mode.startsWith('wheel')){
     const pos=await p.locator('.ph-feed').evaluate(e=>{const r=e.getBoundingClientRect();return {x:r.x+r.width/2,y:(Math.max(0,r.top)+Math.min(innerHeight,r.bottom))/2}});
     await p.mouse.move(pos.x,pos.y);await p.mouse.wheel(0,500);
   }else{
     // Calibrate the independent raw parked offset from actual line
     // wrapping at the future main-pane width. Restore the old layout
     // before scrolling; the final handoff is a genuine viewport resize.
     let amount=500;
     if(mode==='stale fit')amount=await control.evaluate((e,width)=>{
       const base=e.closest('.ph-main'),space=base.parentElement,sidebar=space.querySelector('.ph-sidebar'),feed=e.closest('.ph-feed'),
         flex=base.style.flex,old=feed.scrollTop,y=scrollY,top=e.getBoundingClientRect().top;
       const target=(space.clientWidth-innerWidth+width-sidebar.getBoundingClientRect().width)/2;
       base.style.flex="0 0 "+target+"px";
       const delta=e.getBoundingClientRect().top-top;
       base.style.flex=flex;feed.scrollTop=old;scrollTo({top:y,behavior:'instant'});
       return Math.round(delta);
     },width);
     assert.ok(amount>100);
     await p.locator('.ph-feed').evaluate((e,y)=>e.scrollBy({top:y,behavior:'instant'}),amount);
   }
   await p.waitForFunction(({original,offset})=>ends.slice(original).some(e=>e.target==='ph-feed'&&e.feed>offset+100),{original,offset:before.feed});await settle();
   const away=await control.evaluate(e=>geo(e));assert.ok(away.focus&&!away.full&&away.feed>before.feed+100,JSON.stringify({before,away}));
   if(mode==='raw return'||mode==='wheel return'){
     const original=await p.evaluate(()=>ends.length);if(mode==='wheel return')await p.mouse.wheel(0,-500);else await p.locator('.ph-feed').evaluate((e,y)=>e.scrollTo({top:y,behavior:'instant'}),before.feed);
     await p.waitForFunction(({original,offset})=>ends.slice(original).some(e=>e.target==='ph-feed'&&Math.abs(e.feed-offset)<1),{original,offset:before.feed});await settle();
   }
 }else if(mode==='wheel page'){
   // Bring the focused author to the feed's top at page origin first.
   await p.evaluate(()=>scrollTo({top:0,behavior:'instant'}));
   await control.evaluate(e=>{const f=e.closest('.ph-feed'),r=e.getBoundingClientRect(),b=f.getBoundingClientRect();f.scrollTop+=r.top-b.top-8;});await settle();
   const initial=await control.evaluate(e=>geo(e));assert.ok(initial.focus&&initial.full&&initial.hit,JSON.stringify(initial));
   const original=await p.evaluate(()=>ends.length);
   const pos=await p.locator('.ph-main .ph-head').evaluate(e=>{const r=e.getBoundingClientRect();return{x:r.x+r.width/2,y:r.y+10}});
   await p.mouse.move(pos.x,pos.y);await p.mouse.wheel(0,500);
   await p.waitForFunction(original=>ends.slice(original).some(e=>e.target==='page'&&e.y>50),original);await settle();
 }else if(mode==='newer'){await p.locator('.ph-side .ph-control').focus();}
 if(mode==='passive'){const prior=await control.evaluate(e=>geo(e));await p.evaluate(()=>passiveLayout());const kept=await control.evaluate(e=>geo(e));assert.ok(kept.focus&&!kept.full);assert.deepEqual([kept.y,kept.feed],[prior.y,prior.feed]);}
 const ready=await control.evaluate(e=>geo(e));await p.evaluate(()=>reveals.length=0);
 await p.setViewportSize({width,height});await p.waitForFunction(width=>trace.length===(width<=750?4:2),width);await p.waitForTimeout(160);
 const after=await p.locator('.ph-side h2').evaluate(e=>geo(e)),trace=await p.evaluate(()=>window.trace);
 const reveals=await p.evaluate(()=>window.reveals),events=await p.evaluate(()=>({ends,wheels})),back=await p.locator('.ph-side .ph-control').evaluate(e=>geo(e));
 console.log('HANDOFF',JSON.stringify({width,height,scale,dir,before,beforeTitle,after,trace,requests,mode,ready,reveals,events,back}));
 assert.equal(requests,0);
 if(mode==='newer'){assert.ok(back.focus&&!after.focus);assert.deepEqual(reveals,[]);}
 else if(['raw feed','wheel feed','wheel page','wheel return','passive','stale fit'].includes(mode)){
   assert.ok(ready.focus&&after.focus);assert.equal(ready.full,mode==='wheel return');assert.deepEqual(reveals,[]);
   if(mode.startsWith('wheel'))assert.ok(events.wheels.includes(500));
   if(mode==='wheel return')assert.ok(events.wheels.includes(-500));
   if(mode.startsWith('raw')||mode==='passive'||mode==='stale fit')assert.deepEqual(events.wheels,[]);
   if(mode==='stale fit'){const old=trace.find(t=>t.kind==='detail'&&t.phase==='before callback').prior;assert.ok(old.focus&&old.full&&old.hit,JSON.stringify({ready,old}));}
 }else{
   assert.ok(ready.focus&&ready.full&&after.focus&&after.full&&after.hit,JSON.stringify({ready,after}));
   if(mode==='raw return')assert.deepEqual(events.wheels,[]);
   if(mode==='ordinary')assert.deepEqual(reveals,[]);
   else assert.deepEqual(reveals,[{block:'nearest',inline:'nearest',behavior:'instant'}]);
 }
});
