// Detached native Profile standing display, exact production standingReport
// and showStanding source bodies. Model the observed WebKit synchronous
// focus-cleared Range with an explicit inert focus listener in Chromium.
// This is deterministic model evidence, not a WebKit browser result.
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
for(const width of [320,1180])for(const backward of [false,true])for(const mode of ['review changed title passive','review changed title external','review removed passive','review changed both','review mixed changed title','review newer external','review newer local','review external changed text','review self changed title','review same receipt'])
test(`Profile standing detached synchronous clear model ${width} ${backward?'backward':'forward'} ${mode}`,async t=>{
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
  const make=new Function('u','modal','targets','standing',`const {node,button:control,taskLabel:label,countLabel:count,memberDisplayName,elementPlacement}=u;\n${helpers}\n${report}\n${show}\nreturn {standingReport,showStanding};`);
  const {standingReport,showStanding}=make(u,modal,targets,standing),now=1799999900;
  const initial={member:'eng',as_of:now,work:{approved:1,contributions:2,checked:1,used:1}};
  initial.work.latest={key:'peer:31',title:'Fictional reviewed work',outcome:'approved',reviewer:'coordinator',at:now-245};
  const shown=data=>showStanding(standingReport(data,id=>id==='coordinator'?'Aster':'Sam',()=>{throw Error('No task activation allowed');}));
  window.fixture={shown,initial};shown(initial);modal.showModal();
 },{ui,helpers,report,show,mode});
 const panel=p.locator('#profile-standing'),count=panel.getByText('1 approved',{exact:true});await count.waitFor();
 const control=panel.locator('button[data-key="peer:31"]');
 await control.focus();
 const before=await panel.evaluate((el,{backward,mode})=>{
  const review=el.querySelector('button[data-key]');
  const selected=['review changed title external','review external changed text'].includes(mode)?document.getElementById('description'):
    mode==='review self changed title'?review.querySelector('bdi'):
      Array.from(el.querySelectorAll(':scope > div > small')).find(n=>n.textContent==='1 approved');
  const n=selected.firstChild,end=mode==='review mixed changed title'?review.querySelector('bdi').firstChild:n,s=getSelection();
  const from=2,to=['review changed title external','review external changed text'].includes(mode)?15:end.length;
  if(backward)s.setBaseAndExtent(end,to,n,from);else s.setBaseAndExtent(n,from,end,to);
  const range=s.getRangeAt(0),positive=range.toString(),glyph=new Range();glyph.setStart(n,from);glyph.setEnd(n,from+1);
  const g=glyph.getBoundingClientRect(),hit=g.width>0&&g.height>0&&selected.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2));
  const rows=[...el.children],changes=[];new MutationObserver(entries=>changes.push(...entries.map(e=>e.type))).observe(el,{subtree:true,childList:true,characterData:true,attributes:true});
  window.held={n,selected,row:selected.parentElement,anchor:s.anchorNode,focus:s.focusNode,a:s.anchorOffset,b:s.focusOffset,copy:s.toString(),active:document.activeElement,rows,changes,review:el.querySelector('button[data-key]')};
  return {copy:s.toString(),positive,exact:s.anchorNode===(backward?end:n)&&s.focusNode===(backward?n:end)&&s.anchorOffset===(backward?to:from)&&s.focusOffset===(backward?from:to),collapsed:s.isCollapsed,hasFocus:document.hasFocus(),active:document.activeElement.id||document.activeElement.dataset.key,hit,rows:rows.map(row=>row.textContent)};
 },{backward,mode});
 assert.ok(before.exact&&!before.collapsed&&before.hasFocus&&before.hit&&before.copy&&before.positive,JSON.stringify(before));
 if(mode!=='review mixed changed title')assert.equal(before.copy,before.positive);
 assert.equal(before.active,'peer:31');
 if(['review changed title external','review external changed text'].includes(mode))assert.equal(before.copy,'parate fictio');
 else if(mode==='review self changed title')assert.equal(before.copy,'ctional reviewed work');
 else if(mode==='review mixed changed title')assert.ok([before.copy,before.positive].every(text=>text.includes('approved')&&text.includes('Fictional reviewed work')),JSON.stringify(before));
 else assert.equal(before.copy,'approved');
 await p.evaluate(mode=>{
  const {shown,initial}=fixture;const next={...initial,work:{...initial.work}},held=window.held;
  window.model={handoffs:0,newer:null};
  // Model only a synchronous change during the actual native replacement
  // focus event, never the selection before the current display changes.
  document.addEventListener('focusin',event=>{
    if(event.target===held.active||!document.getElementById('profile-standing').contains(event.target))return;
    window.model.handoffs++;
    const s=getSelection();
    if(mode==='review newer external'||mode==='review newer local'){
      const n=mode==='review newer external'?document.getElementById('description').firstChild:
        [...document.querySelectorAll('#profile-standing small')].find(el=>el.textContent.startsWith('3 contributions')).firstChild;
      s.setBaseAndExtent(n,0,n,7);window.model.newer={n,copy:s.toString()};return;
    }
    if(mode==='review external changed text')document.getElementById('description').firstChild.replaceData(2,13,'Changed detail');
    s.removeAllRanges();
  },{once:true});
  next.work.contributions=3;
  if(mode!=='review same receipt'&&mode!=='review removed passive')next.work.latest={...next.work.latest,title:'Changed reviewed work'};
  if(mode==='review changed both')next.work.approved=2;
  if(mode==='review removed passive')delete next.work.latest;
  shown(next);
 },mode);
 const after=await panel.evaluate(el=>{
  const h=window.held,s=getSelection(),rows=[...el.children];
  return {handoffs:model.handoffs,newerExact:!!model.newer&&s.anchorNode===model.newer.n&&s.focusNode===model.newer.n&&s.anchorOffset===0&&s.focusOffset===7&&s.toString()===model.newer.copy,copy:s.toString(),collapsed:s.isCollapsed,range:s.rangeCount,exact:s.anchorNode===h.anchor&&s.focusNode===h.focus&&s.anchorOffset===h.a&&s.focusOffset===h.b,
   attached:h.n.isConnected&&h.selected.isConnected&&h.row.isConnected,active:document.activeElement===h.active,activeId:document.activeElement.id||document.activeElement.dataset.key,activeTag:document.activeElement.tagName,activeCaption:document.activeElement.textContent,hasFocus:document.hasFocus(),
   retained:rows.map(row=>h.rows.includes(row)),current:rows.map(row=>row.textContent),reviewSame:!h.review||el.querySelector('button[data-key]')===h.review,changes:h.changes};
 });
 console.log('PROFILE_STANDING_LOCAL_FOCUS',JSON.stringify({width,backward,mode,before,after}));
 assert.ok(after.hasFocus,JSON.stringify(after));assert.deepEqual(forbidden,[]);
 assert.ok(after.current.some(x=>x.includes('3 contributions')),JSON.stringify(after));
 assert.ok(after.current.includes(mode==='review changed both'?'2 approved':'1 approved'),JSON.stringify(after));
 if(mode==='review same receipt'){
   assert.equal(after.handoffs,0);assert.ok(after.reviewSame&&after.active,JSON.stringify(after));
 }else if(mode==='review removed passive'){
   assert.equal(after.handoffs,1);assert.ok(!after.active&&!after.reviewSame&&after.activeTag==='H3'&&after.activeCaption==='Reviews and credit',JSON.stringify(after));
 }else{
   assert.equal(after.handoffs,1);assert.ok(!after.active&&!after.reviewSame&&after.activeId==='peer:31',JSON.stringify(after));
 }
 if(mode.startsWith('review newer'))assert.ok(after.newerExact&&!after.collapsed&&after.copy,JSON.stringify(after));
 else if(['review changed both','review mixed changed title','review external changed text','review self changed title'].includes(mode))assert.ok(after.collapsed&&!after.copy,JSON.stringify(after));
 else assert.ok(after.exact&&!after.collapsed&&after.copy===before.copy&&after.attached,JSON.stringify(after));
});
