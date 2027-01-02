// Exact detached passive Profile Reviews and credit display. No runtime,
// actual read, review/task activation, write or external request.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict'),{before,after,test}=require('node:test'),{chromium}=require('playwright-core');
const source=name=>fs.readFileSync(path.join(__dirname,'../portal',name),'utf8');
const css=source('style.css'),ui=source('ui.js'),work=source('worklog.js'),html=source('index.html');
function extract(start,end){const a=work.indexOf(start),b=work.indexOf(end,a+start.length);assert.ok(a>=0&&b>a);return work.slice(a,b);}
const helpers=extract('const button=(caption,run,cls="task-action")','// A changed page can contain many older reports');
const report=extract('function standingReport(data,name,openTask)','export function conversationTools(');
const show=extract('  function showStanding(report,retryAnchor=null)','  async function loadStanding(');
const close=html.match(/<div class="side-head"><h3 id="side-title">Profile<\/h3>\s*<button id="side-close"[\s\S]+?<\/button><\/div>/)?.[0];
assert.ok(close,'Current actual Profile Close and title markup');
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const width of [320,1180])for(const backward of [false,true])for(const mode of ['unchanged review prefix','positive clock passage','zero clock edge','changed summary','intervening receipt','unchanged passive summary'])
test(`Profile standing visible unfocused ${width} ${backward?'backward':'forward'} ${mode}`,async t=>{
 const host=await browser.newPage({offline:true,serviceWorkers:'block',reducedMotion:'reduce',viewport:{width,height:760}});t.after(()=>host.close());
 const forbidden=[],errors=[];host.on('pageerror',e=>errors.push(e.message));await host.route('**/*',r=>{forbidden.push(r.request().url());return r.abort()});
 await host.setContent('<!doctype html><style>body{margin:0}button{height:44px}iframe{display:block;width:100%;height:700px;border:0}</style><button id="parent-focus" type="button">Other region</button><iframe title="Fictional Profile"></iframe>');
 const frame=host.frames()[1];assert.ok(frame);
 // Current local Profile hierarchy, ordinary detached viewport. No app init.
 await frame.setContent(`<!doctype html><html dir="ltr"><meta name="viewport" content="width=device-width,initial-scale=1"><style>${css}</style><dialog id="detail" data-side="profile" aria-labelledby="side-title" style="width:min(96vw,460px);height:640px;max-height:95vh"><div id="chat-body" style="display:block;min-height:0;height:100%"><aside id="chat-side" aria-labelledby="side-title" style="max-height:none;height:100%;width:100%">${close}<section id="person-more" tabindex="0" aria-labelledby="side-title" style="max-height:none;min-height:0;overflow:auto"><strong id="profile-name">Fictional current member</strong><p id="description">Separate fictional profile caption</p><section id="profile-standing" aria-label="Reviews and credit" aria-live="polite"></section></section></aside></div></dialog></html>`);
 await frame.evaluate(async({ui,helpers,report,show})=>{
  const url=URL.createObjectURL(new Blob([ui],{type:'text/javascript'})),u=await import(url);
  const modal=document.getElementById('detail'),targets={profile:document.getElementById('person-more')},standing=document.getElementById('profile-standing');
  const make=new Function('u','modal','targets','standing',`const {node,button:control,taskLabel:label,countLabel:count,memberDisplayName,elementPlacement,spliceSelectedText}=u;\n${helpers}\n${report}\n${show}\nreturn {standingReport,showStanding};`);
  const {standingReport,showStanding}=make(u,modal,targets,standing),now=1799999900,activation=[];
  // Complete counters as in supported standing projection. The exact latest
  // reviewer stays current and the same receipt's absolute time never changes.
  const initial={member:'eng',as_of:now,joined_at:now-1000,work:{approved:1,changes:0,awaiting:0,contributions:2,checked:1,used:1,adopters:1,contested:0,latest:{key:'peer:31',title:'Fictional reviewed work',outcome:'approved',reviewer:'coordinator',at:now-245}}};
  const shown=data=>showStanding(standingReport(data,id=>id==='coordinator'?'Fictional reviewer':'Fictional member',()=>{activation.push('Unexpected task activation');throw Error('No task activation allowed');}));
  window.fixture={shown,initial,activation};shown(initial);modal.showModal();
  window.clicks=[];document.addEventListener('click',e=>{clicks.push({trusted:e.isTrusted,tag:e.target.tagName,control:!!e.target.closest('button,a,summary')});e.preventDefault();e.stopImmediatePropagation()},true);window.copyRecords=[];document.addEventListener('copy',e=>{copyRecords.push({trusted:e.isTrusted,text:getSelection().toString()});e.preventDefault()},true);
 },{ui,helpers,report,show});
 const panel=frame.locator('#profile-standing'),control=panel.locator('button[data-key="peer:31"]');
 await panel.getByText('1 approved',{exact:true}).waitFor();await control.focus();
 const points=await panel.evaluate((el,mode)=>{
  const review=el.querySelector('button[data-key]'),clock=review.querySelector('time'),summary=[...el.querySelectorAll(':scope > div > small')].find(n=>n.textContent==='1 approved');
  const point=(n,i)=>{for(const at of [i-1,i]){if(at<0||at>=n.length)continue;const r=new Range();r.setStart(n,at);r.setEnd(n,at+1);for(const b of r.getClientRects())if(b.width&&b.height)for(const f of [.05,.25,.5,.75,.95]){const x=b.x+b.width*f,y=b.y+b.height/2,hit=document.elementFromPoint(x,y),caret=document.caretRangeFromPoint(x,y);if(n.parentElement.contains(hit)&&caret?.startContainer===n&&caret.startOffset===i)return{x,y};}}return null};
  const byline=[...review.childNodes].find(n=>n.nodeType===Node.TEXT_NODE&&n.data.includes('Approved by')),contribution=[...el.querySelectorAll(':scope > div > small')].find(n=>n.textContent.startsWith('2 contributions'));return {a:point(summary.firstChild,1),b:point(['positive clock passage','zero clock edge'].includes(mode)?clock.firstChild:mode==='intervening receipt'?contribution.firstChild:['unchanged review prefix','changed summary'].includes(mode)?byline:summary.firstChild,mode==='positive clock passage'?3:mode==='zero clock edge'?0:7)};
 },mode);
 assert.ok(points.a&&points.b,JSON.stringify(points));const a=backward?points.b:points.a,b=backward?points.a:points.b;await host.mouse.move(a.x,a.y+44);await host.mouse.down();await host.mouse.move(b.x,b.y+44,{steps:12});await host.mouse.up();
 const before=await panel.evaluate((el,{mode,backward})=>{
  const review=el.querySelector('button[data-key]'),clock=review.querySelector('time'),byline=[...review.childNodes].find(n=>n.nodeType===Node.TEXT_NODE&&n.data.includes('Approved by'));
  const summary=[...el.querySelectorAll(':scope > div > small')].find(n=>n.textContent==='1 approved');
  const contribution=[...el.querySelectorAll(':scope > div > small')].find(n=>n.textContent.startsWith('2 contributions'));const left=summary.firstChild,right=['positive clock passage','zero clock edge'].includes(mode)?clock.firstChild:mode==='intervening receipt'?contribution.firstChild:['unchanged review prefix','changed summary'].includes(mode)?byline:left;
  const s=getSelection(),range=s.rangeCount?s.getRangeAt(0):null;const rightEnd=backward?s.anchorNode:s.focusNode,rightOffset=backward?s.anchorOffset:s.focusOffset;const zero=mode==='zero clock edge'&&((rightEnd===clock&&rightOffset===0)||(rightEnd===byline&&rightOffset===byline.length)||(rightEnd===review&&rightOffset===[...review.childNodes].indexOf(clock)));window.held={review,clock,byline,summary,left,right,anchor:s.anchorNode,head:s.focusNode,a:s.anchorOffset,b:s.focusOffset,copy:s.toString(),direction:s.direction,active:document.activeElement};
  return {copy:s.toString(),positive:range?.toString(),direction:s.direction,exact:backward?s.focusNode===left&&(s.anchorNode===right||zero):s.anchorNode===left&&(s.focusNode===right||zero),collapsed:s.isCollapsed,hasFocus:document.hasFocus(),active:document.activeElement.dataset.key,clock:clock.textContent,absolute:clock.dateTime,zeroBoundary:[rightEnd.nodeName,rightOffset,rightEnd===byline,rightEnd===clock,rightEnd===review],clicks};
 },{mode,backward});
 console.log('DRAG_PRECONDITION',JSON.stringify({width,backward,mode,points,before}));
 assert.ok(before.exact&&!before.collapsed&&before.hasFocus&&before.copy&&before.positive&&before.clicks.every(x=>x.trusted&&!x.control),JSON.stringify(before));assert.equal(before.direction,backward?'backward':'forward');
 if(mode==='positive clock passage')assert.ok(before.copy.includes('4m '),JSON.stringify(before));else if(['unchanged review prefix','changed summary'].includes(mode))assert.ok(before.copy.endsWith('Approve')&&before.copy.includes('Fictional reviewed work'));else if(mode==='intervening receipt')assert.ok(before.copy.includes('Fictional reviewed work')&&before.copy.endsWith('2 contr'),before.copy);else if(mode==='zero clock edge')assert.ok(before.copy.endsWith(' · ')&&!before.copy.includes('4m ago'),before.copy);else assert.equal(before.copy,' appro');
 await host.keyboard.press('ControlOrMeta+c');await frame.waitForFunction(()=>copyRecords.length===1);assert.deepEqual(await frame.evaluate(()=>copyRecords),[{trusted:true,text:before.copy}]);
 // Genuine parent sibling click, not an overridden hasFocus value.
 await host.locator('#parent-focus').click();assert.equal(await host.evaluate(()=>document.activeElement.id),'parent-focus');
 const blurred=await frame.evaluate(()=>{const h=held,s=getSelection();return {focus:document.hasFocus(),visible:document.visibilityState,copy:s.toString(),direction:s.direction,exact:s.anchorNode===h.anchor&&s.focusNode===h.head&&s.anchorOffset===h.a&&s.focusOffset===h.b};});
 assert.deepEqual(blurred,{focus:false,visible:'visible',copy:before.copy,direction:before.direction,exact:true});
 await frame.evaluate(mode=>{const {initial,shown}=fixture;shown({...initial,as_of:initial.as_of+(mode==='intervening receipt'?0:120),work:{...initial.work,approved:mode==='changed summary'?2:1,contributions:2,latest:mode==='intervening receipt'?{...initial.work.latest,title:'Changed reviewed work'}:initial.work.latest}});},mode);
 const sample=()=>panel.evaluate(el=>{const h=held,s=getSelection(),review=el.querySelector('button[data-key]'),clock=review.querySelector('time');return {copy:s.toString(),collapsed:s.isCollapsed,direction:s.direction,exact:s.anchorNode===h.anchor&&s.focusNode===h.head&&s.anchorOffset===h.a&&s.focusOffset===h.b,hasFocus:document.hasFocus(),visible:document.visibilityState,reviewSame:review===h.review,reviewKey:review.dataset.key,reviewTitle:review.querySelector('bdi').textContent,clock:clock.textContent,absolute:clock.dateTime,summarySame:h.summary.isConnected,summaryText:h.summary.textContent,rows:[...el.children].map(row=>row.textContent)};});
 const after=await sample();assert.equal(await host.evaluate(()=>document.activeElement.id),'parent-focus','Passive render cannot steal parent focus');assert.equal(after.hasFocus,false);assert.equal(after.visible,'visible');
 assert.ok((mode==='intervening receipt'?!after.reviewSame:mode==='unchanged passive summary'||after.reviewSame)&&after.reviewKey==='peer:31'&&after.reviewTitle===(mode==='intervening receipt'?'Changed reviewed work':'Fictional reviewed work')&&after.clock===(mode==='intervening receipt'?'4m ago':'6m ago')&&after.absolute===before.absolute&&after.rows.some(x=>x.includes('2 contributions'))&&after.rows.includes(mode==='changed summary'?'2 approved':'1 approved'),JSON.stringify(after));
 await host.keyboard.press('Tab');assert.ok(await frame.evaluate(()=>document.hasFocus()),'Native Tab re-enters child');
 const refocused=await sample();
 if(refocused.copy){await host.keyboard.press('ControlOrMeta+c');await frame.waitForFunction(()=>copyRecords.length===2);assert.deepEqual(await frame.evaluate(()=>copyRecords),[{trusted:true,text:before.copy},{trusted:true,text:refocused.copy}]);}
 else assert.deepEqual(await frame.evaluate(()=>copyRecords),[{trusted:true,text:before.copy}]);
 console.log('PROFILE_STANDING_VISIBLE_BLUR',JSON.stringify({width,backward,mode,before,blurred,after,refocused,copyRecords:await frame.evaluate(()=>copyRecords)}));
 assert.deepEqual(await frame.evaluate(()=>fixture.activation),[]);assert.deepEqual(forbidden,[]);assert.deepEqual(errors,[]);
 if(['positive clock passage','changed summary','intervening receipt'].includes(mode)){assert.equal(after.copy,'');assert.equal(refocused.copy,'');}
 else{assert.ok(after.exact&&refocused.exact&&after.summarySame&&refocused.summarySame);assert.equal(after.copy,before.copy);assert.equal(refocused.copy,before.copy);assert.equal(after.direction,before.direction);assert.equal(refocused.direction,before.direction);}
});
