// Detached native Profile standing display, exact production standingReport
// and showStanding source bodies. No app launch, operation or external read.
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
for(const width of [320,1180])for(const backward of [false,true])for(const mode of ['reader own title','reader own changed clock','reader changed title','review changed title passive','review changed both','review changed title external','review removed passive'])
test(`Profile standing detached current focus handoff passage ${width} ${backward?'backward':'forward'} ${mode}`,async t=>{
 const p=await browser.newPage({offline:true,serviceWorkers:'block',reducedMotion:'reduce',viewport:{width,height:760}});t.after(()=>p.close());
 const forbidden=[];await p.route('**/*',r=>{forbidden.push(r.request().url());return r.abort()});
 // Actual local Profile hierarchy from index.html; compact detached reader
 // sizing only, not a substitute for mounted viewport coverage.
 await p.setContent(`<!doctype html><html dir="ltr"><meta name="viewport" content="width=device-width,initial-scale=1"><style>${css}</style><dialog id="detail" data-side="profile" aria-labelledby="side-title" style="width:min(96vw,460px);height:700px;max-height:95vh"><div id="chat-body" style="display:block;min-height:0;height:100%"><aside id="chat-side" aria-labelledby="side-title" style="max-height:none;height:100%;width:100%">${close}<section id="person-more" tabindex="0" aria-labelledby="side-title" style="max-height:none;min-height:0;overflow:auto"><strong id="profile-name">Fictional current member</strong><p id="description">Separate fictional profile caption</p><section id="profile-standing" aria-label="Reviews and credit" aria-live="polite"></section></section></aside></div></dialog></html>`);
 await p.evaluate(async({ui,helpers,report,show,mode})=>{
  const url=URL.createObjectURL(new Blob([ui],{type:'text/javascript'})),u=await import(url);
  const modal=document.getElementById('detail'),targets={profile:document.getElementById('person-more')},standing=document.getElementById('profile-standing');
  // No conversationTools init, read, callback or action. Exactly its passive
  // display helper and dependencies, with a rejecting review callback.
  const make=new Function('u','modal','targets','standing',`const {node,button:control,taskLabel:label,countLabel:count,memberDisplayName,elementPlacement,spliceSelectedText}=u;\n${helpers}\n${report}\n${show}\nreturn {standingReport,showStanding};`);
  const {standingReport,showStanding}=make(u,modal,targets,standing),now=1799999900;
  const initial={member:'eng',as_of:now,work:{approved:1,contributions:2,checked:1,used:1}};
  initial.work.latest={key:'peer:31',title:'Fictional reviewed work',outcome:'approved',reviewer:'coordinator',at:now-245};
  const shown=data=>showStanding(standingReport(data,id=>id==='coordinator'?'Aster':'Sam',()=>{throw Error('No task activation allowed');}));
  window.fixture={shown,initial};shown(initial);modal.showModal();
 },{ui,helpers,report,show,mode});
 const panel=p.locator('#profile-standing'),count=panel.getByText('1 approved',{exact:true});await count.waitFor();
 const control=mode.startsWith('reader')?p.locator('#person-more'):panel.locator('button[data-key="peer:31"]');
 await control.focus();
 const before=await panel.evaluate((el,{backward,mode})=>{
  const review=el.querySelector('button[data-key]');
  const selected=mode==='review changed title external'?document.getElementById('description'):
    mode.startsWith('review')?Array.from(el.querySelectorAll(':scope > div > small')).find(n=>n.textContent==='1 approved'):
      mode==='reader own changed clock'?review.querySelector('time'):review.querySelector('bdi');
  const n=selected.firstChild,s=getSelection(),from=mode.startsWith('review')?2:0,to=mode==='review changed title external'?15:n.length;
  if(backward)s.setBaseAndExtent(n,to,n,from);else s.setBaseAndExtent(n,from,n,to);
  const range=s.getRangeAt(0),positive=range.toString(),glyph=new Range();glyph.setStart(n,from);glyph.setEnd(n,from+1);
  const g=glyph.getBoundingClientRect(),hit=g.width>0&&g.height>0&&selected.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2));
  const rows=[...el.children],changes=[];new MutationObserver(entries=>changes.push(...entries.map(e=>e.type))).observe(el,{subtree:true,childList:true,characterData:true,attributes:true});
  window.held={n,selected,row:selected.parentElement,anchor:s.anchorNode,focus:s.focusNode,a:s.anchorOffset,b:s.focusOffset,copy:s.toString(),active:document.activeElement,rows,changes,review:el.querySelector('button[data-key]')};
  return {copy:s.toString(),positive,exact:s.anchorNode===n&&s.focusNode===n&&s.anchorOffset===(backward?to:from)&&s.focusOffset===(backward?from:to),collapsed:s.isCollapsed,hasFocus:document.hasFocus(),active:document.activeElement.id||document.activeElement.dataset.key,hit,rows:rows.map(row=>row.textContent)};
 },{backward,mode});
 assert.ok(before.exact&&!before.collapsed&&before.hasFocus&&before.hit&&before.copy===before.positive,JSON.stringify(before));
 assert.equal(before.active,mode.startsWith('reader')?'person-more':'peer:31');
 assert.equal(before.copy,mode==='review changed title external'?'parate fictio':mode.startsWith('review')?'approved':mode==='reader own changed clock'?'4m ago':'Fictional reviewed work');
 await p.evaluate(mode=>{
  const {shown,initial}=fixture;const next={...initial,work:{...initial.work}};
  next.work.contributions=3;
  if(mode==='reader own changed clock')next.as_of+=120;
  if(mode.includes('changed title')||mode==='review changed both')next.work.latest={...next.work.latest,title:'Changed reviewed work'};
  if(mode==='review changed both')next.work.approved=2;
  if(mode==='review removed passive')delete next.work.latest;
  shown(next);
 },mode);
 const after=await panel.evaluate(el=>{
  const h=window.held,s=getSelection(),rows=[...el.children];
  return {copy:s.toString(),collapsed:s.isCollapsed,range:s.rangeCount,exact:s.anchorNode===h.anchor&&s.focusNode===h.focus&&s.anchorOffset===h.a&&s.focusOffset===h.b,
   attached:h.n.isConnected&&h.selected.isConnected&&h.row.isConnected,active:document.activeElement===h.active,activeId:document.activeElement.id||document.activeElement.dataset.key,activeTag:document.activeElement.tagName,activeCaption:document.activeElement.textContent,hasFocus:document.hasFocus(),
   retained:rows.map(row=>h.rows.includes(row)),current:rows.map(row=>row.textContent),reviewSame:!h.review||el.querySelector('button[data-key]')===h.review,changes:h.changes};
 });
 console.log('PROFILE_STANDING_LOCAL_FOCUS',JSON.stringify({width,backward,mode,before,after}));
 assert.ok(after.hasFocus,JSON.stringify(after));assert.deepEqual(forbidden,[]);
 assert.ok(after.current.some(x=>x.includes('3 contributions')),JSON.stringify(after));
 assert.ok(after.current.includes(mode==='review changed both'?'2 approved':'1 approved'),JSON.stringify(after));
 if(mode.startsWith('reader'))assert.ok(after.active&&after.activeId==='person-more',JSON.stringify(after));
 else if(mode==='review removed passive')assert.ok(!after.active&&!after.reviewSame&&after.activeTag==='H3'&&after.activeCaption==='Reviews and credit',JSON.stringify(after));
 else assert.ok(!after.active&&!after.reviewSame&&after.activeId==='peer:31',JSON.stringify(after));
 if(mode==='reader own title'||mode==='reader own changed clock')assert.ok(after.reviewSame,JSON.stringify(after));
 if(mode.includes('changed title')||mode==='review changed both')assert.ok(!after.reviewSame&&after.current.some(x=>x.includes('Changed reviewed work')),JSON.stringify(after));
 if(['reader own changed clock','reader changed title','review changed both'].includes(mode))assert.ok(after.collapsed&&!after.copy&&!after.attached,JSON.stringify(after));
 else assert.ok(after.exact&&!after.collapsed&&after.copy===before.copy&&after.attached,JSON.stringify(after));
});
