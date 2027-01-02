// Ordinary passive Team linked-target reading. Same lawful fictional group:7
// target44/earlier43 as the existing mounted passive selected-target fixture.
// Actual source presentation/reconciliation only, no app startup or action.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict'),{test,before,after}=require('node:test'),{chromium}=require('playwright-core');
const read=n=>fs.readFileSync(path.join(__dirname,'../portal',n),'utf8'),src=read('worklog.js'),css=read('style.css'),ui='data:text/javascript;base64,'+Buffer.from(read('ui.js')).toString('base64'),html=read('index.html').match(/<dialog id="team-task"[\s\S]*?<\/dialog>/)[0];
const cut=(a,b)=>{const i=src.indexOf(a),j=src.indexOf(b,i);assert.ok(i>=0&&j>i);return src.slice(i,j)};
const clockDefs=cut('const taskDateOptions=','function validReport('),discussion=cut('  function discussionTitle(','  function selectedContext('),heading=cut('  function heading(','  const readingIds='),selectedPage=cut('  function selectedReadingPage(','  // Keep only an unchanged focused read action'),render=cut('  function render(...children){','  const outputKeys=');
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser.close());
for(const [width,dir,forcedColors] of [[390,'rtl','active'],[1180,'ltr','none']])for(const backward of [false,true])for(const mode of ['unchanged','changed'])test('Team linked exact target visible blur '+[width,backward,mode].join(' '),async t=>{
 const host=await browser.newPage({viewport:{width,height:760},forcedColors,offline:true,serviceWorkers:'block',reducedMotion:'reduce'});t.after(()=>host.close());const req=[],errors=[];host.on('pageerror',e=>errors.push(e.message));await host.route('**/*',r=>{req.push(r.request().url());return r.abort()});
 await host.setContent('<!doctype html><style>body{margin:0}iframe{display:block;width:100%;height:700px;border:0}button{height:44px}</style><button id=parent-focus type=button>Other region</button><iframe></iframe>');
 const frame=host.frames()[1];assert.ok(frame);
 await frame.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style>'+html+'</html>');
 await frame.evaluate(async({ui,clockDefs,discussion,heading,selectedPage,render})=>{
  const {node,channelTitle,spliceSelectedText,selectedChildRange}=await import(ui),root=document.getElementById('team-task-work'),dialog=document.getElementById('team-task');
  const at=1800000000-20,m={thread:'group:7',id:44,title:'Fictional review group'},data={thread:'group:7',group:{id:7,title:'Fictional review group'},names:{eng:'Sam',owner:'Owner'},items:[{id:43,member_id:'owner',created_at:at-45,body:'Earlier fictional context'},{id:44,member_id:'eng',created_at:at,body:'Test on Android'}]};
  window.actions=[];const make=Function('node','channelTitle','spliceSelectedText','selectedChildRange','root','dialog','m','data',clockDefs+'\n'+heading+'\n'+discussion+'\n'+selectedPage+'\n'+render+`
   const team=true,embedded=root.id==="directory-work",page={message:m,earlier:true},outputKeys=new WeakMap();
   const action=(caption,run,key,cls="task-action")=>{const b=node("button",cls,caption);b.type="button";b.dataset.workControl=key;b.onclick=()=>{actions.push(key);throw Error("Unexpected action")};return b;};
   const display=(names,id)=>names[id]||id;
   const showTaskList=visible=>{document.getElementById('team-task-list').hidden=!visible};
   const build=packet=>{const box=node("div","task-page");discussion(box,packet,taskClockFormatter());return box;};
   render(build(data));
   return mode=>{const packet={...data,items:[{...data.items[0],body:"Updated fictional context"},{...data.items[1],body:mode==="changed"?"Updated target passage":data.items[1].body}]};
      const box=selectedReadingPage(build(packet));render(box);};`
  )(node,channelTitle,spliceSelectedText,selectedChildRange,root,dialog,m,data);
  dialog.showModal();
  const body=root.querySelector('.task-target .task-copy'),article=body.closest('article'),text=body.firstChild;
  window.held={root,dialog,body,article,text,box:root.firstElementChild};
  window.refresh=make;window.copies=[];window.clicks=[];
  document.addEventListener('copy',e=>{copies.push({trusted:e.isTrusted,text:getSelection().toString()});e.preventDefault()},true);
  document.addEventListener('click',e=>{clicks.push({tag:e.target.tagName,control:!!e.target.closest('button,a,summary'),trusted:e.isTrusted});e.preventDefault()},true);
 },{ui,clockDefs,discussion,heading,selectedPage,render});
 await frame.evaluate(()=>held.body.scrollIntoView({block:'center',behavior:'instant'}));
 const points=await frame.evaluate(()=>{const h=held,n=h.text,point=i=>{for(const at of [i-1,i]){const q=new Range();q.setStart(n,at);q.setEnd(n,at+1);for(const r of q.getClientRects())if(r.width&&r.height)for(const f of [.05,.25,.5,.75,.95]){const x=r.x+r.width*f,y=r.y+r.height/2,hit=document.elementFromPoint(x,y),caret=document.caretRangeFromPoint(x,y);if(h.body.contains(hit)&&!hit.closest('button,a,summary')&&caret?.startContainer===n&&caret.startOffset===i)return {x,y};}}return null;};return {a:point(2),b:point(8)};});
 assert.ok(points.a&&points.b,JSON.stringify(points));const a=backward?points.b:points.a,b=backward?points.a:points.b;await host.mouse.move(a.x,a.y+44);await host.mouse.down();await host.mouse.move(b.x,b.y+44,{steps:12});await host.mouse.up();
 const sample=()=>frame.evaluate(()=>{const h=held,s=getSelection(),current=h.root.querySelector('.task-target'),body=current?.querySelector('.task-copy');return {copy:s.toString(),direction:s.direction,collapsed:s.isCollapsed,offsets:[s.anchorOffset,s.focusOffset],exact:s.anchorNode===h.text&&s.focusNode===h.text,active:document.activeElement===h.dialog?'dialog':document.activeElement===document.body?'body':document.activeElement.tagName,focus:document.hasFocus(),visible:document.visibilityState,articleSame:current===h.article&&h.article.isConnected,bodySame:body===h.body&&body.firstChild===h.text,boxSame:h.root.firstElementChild===h.box,source:current?.dataset.taskPassage,body:body?.textContent,context:h.root.querySelector('.task-context .task-copy')?.textContent,clicks:clicks.slice()};});
 const initial=await sample();assert.ok(initial.focus&&initial.visible==='visible'&&!initial.collapsed&&initial.exact&&['body','dialog'].includes(initial.active)&&initial.clicks.every(x=>x.trusted&&!x.control),JSON.stringify(initial));
 assert.equal(initial.copy,'st on ');assert.equal(initial.direction,backward?'backward':'forward');assert.deepEqual(initial.offsets,backward?[8,2]:[2,8]);
 await host.keyboard.press('ControlOrMeta+c');await frame.waitForFunction(()=>copies.length===1);assert.deepEqual(await frame.evaluate(()=>copies),[{trusted:true,text:initial.copy}]);
 await host.locator('#parent-focus').click();assert.equal(await host.evaluate(()=>document.activeElement.id),'parent-focus');
 const blurred=await sample();assert.equal(blurred.focus,false);assert.equal(blurred.visible,'visible');assert.equal(blurred.copy,initial.copy);assert.equal(blurred.direction,initial.direction);assert.deepEqual(blurred.offsets,initial.offsets);assert.ok(blurred.exact);
 await frame.evaluate(mode=>refresh(mode),mode);
 const after=await sample();assert.equal(await host.evaluate(()=>document.activeElement.id),'parent-focus');assert.equal(after.focus,false);assert.equal(after.visible,'visible');assert.equal(after.source,JSON.stringify(['group:7',44]));assert.equal(after.context,'Updated fictional context');assert.equal(after.body,mode==='changed'?'Updated target passage':'Test on Android');
 await host.keyboard.press('Tab');assert.ok(await frame.evaluate(()=>document.hasFocus()),'Native Tab re-enters child');
 const refocused=await sample();
 if(refocused.copy){await host.keyboard.press('ControlOrMeta+c');await frame.waitForFunction(()=>copies.length===2);assert.deepEqual(await frame.evaluate(()=>copies),[{trusted:true,text:initial.copy},{trusted:true,text:refocused.copy}]);}
 else assert.deepEqual(await frame.evaluate(()=>copies),[{trusted:true,text:initial.copy}]);
 console.log('LINKED_TARGET_VISIBLE_BLUR',JSON.stringify({width,backward,mode,initial,blurred,after,refocused,copies:await frame.evaluate(()=>copies)}));
 if(mode==='unchanged'){assert.ok(after.articleSame&&after.bodySame&&after.boxSame&&after.exact&&refocused.exact);assert.equal(after.copy,initial.copy);assert.equal(refocused.copy,initial.copy);assert.deepEqual(after.offsets,initial.offsets);assert.deepEqual(refocused.offsets,initial.offsets);assert.equal(after.direction,initial.direction);assert.equal(refocused.direction,initial.direction);}
 else{assert.ok(!after.articleSame&&!after.bodySame);assert.equal(after.copy,'');assert.equal(refocused.copy,'');}
 assert.deepEqual(await frame.evaluate(()=>actions),[]);assert.ok(after.clicks.every(x=>x.trusted&&!x.control));assert.deepEqual(req,[]);assert.deepEqual(errors,[]);
});
