// Offline literal/actual-shaped UI, fictional content. No app, activation,
// server or calendar calls, requests, or reference retrieval.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {before,after,test}=require('node:test'),{chromium}=require('playwright-core');
const portal=path.resolve(__dirname,'../portal'),html=fs.readFileSync(path.join(portal,'index.html'),'utf8');
const css=['style','participants','knowledge','portraits','call-media','stage','team-board'].map(f=>fs.readFileSync(path.join(portal,f+'.css'),'utf8')).join('\n');
const knowledge=html.match(/<dialog id="knowledge"[\s\S]*?<\/dialog>/)[0];
const report=html.match(/<details id="report-help"><summary>[\s\S]*?<\/summary>/)[0]+'<p>Fictional help text.</p></details>';
const calendar=html.match(/<button id="copy-calendar-tag"[^>]*>[\s\S]*?<\/button>/)[0];
const symbol='<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m5 12 4 4 10-10"/></svg>';
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(()=>browser?.close());
for(const [width,height] of [[320,340],[568,300],[1180,760]])
for(const scale of [1,2])for(const dir of ['ltr','rtl'])for(const hasTouch of [false,true])
test('Generic reader controls · '+width+'x'+height+' text='+scale+' '+dir+' '+(hasTouch?'coarse':'fine'),async t=>{
  const p=await browser.newPage({viewport:{width,height},hasTouch,offline:true,serviceWorkers:'block',reducedMotion:'reduce'});
  t.after(()=>p.close());const requests=[];await p.route('**/*',r=>{requests.push(r.request().url());return r.abort();});
  const prefix='<!doctype html><html lang="en" dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style>';
  const failures=[];
  for(const [surface,markup,selector] of [
    ['resources','<main class="shell"><section class="panel" id="access-resources"><details class="settings-disclosure" id="resources" open><summary>Shared resources</summary>'+report+'</details></section></main>','#report-help>summary'],
    ['calendar','<main class="shell"><div id="person-more"><div id="calendar-invite"><div class="row">'+calendar+'<small id="calendar-copy-status" role="status"></small></div><code id="calendar-tag" dir="ltr">Fictional tag</code></div></div></main>','#copy-calendar-tag'],
    ['knowledge',knowledge,'#knowledge .kb-row button']
  ]){
    await p.setContent(prefix+markup+'</html>');
    await p.evaluate(({surface,scale,symbol})=>{
      if(surface==='knowledge'){
        const d=document.querySelector('#knowledge');
        d.querySelector('#knowledge-list').innerHTML='<article class="kb-entry"><button type="button" class="kb-card"><strong>Fictional reading</strong><span class="kb-summary">Invented reference.</span></button><div class="kb-row"><button type="button">'+symbol+'Evidence</button><button type="button">'+symbol+'Source</button><button type="button" class="kb-cite">'+symbol+'Copy</button></div></article>';
        d.showModal();document.activeElement?.blur();
      }
      const nodes=[...document.querySelectorAll('main *,#knowledge,#knowledge *')],sizes=nodes.map(e=>parseFloat(getComputedStyle(e).fontSize));
      if(scale!==1)nodes.forEach((e,i)=>e instanceof HTMLElement&&e.style.setProperty('font-size',sizes[i]*scale+'px','important'));
    },{surface,scale,symbol});
    const result=await p.locator(selector).evaluateAll(controls=>{
      const records=[];
      for(const e of controls){
        e.scrollIntoView({block:'center',inline:'nearest'});
        const b=e.getBoundingClientRect(),x=b.x+b.width/2,y=b.y+b.height/2,hit=(xx,yy)=>e.contains(document.elementFromPoint(xx,yy));
        records.push({label:e.textContent.trim(),width:b.width,height:b.height,center:hit(x,y),fixed:hit(x,y-21)&&hit(x,y+21)&&hit(x-21,y)&&hit(x+21,y),inside:b.left>=-.6&&b.right<=innerWidth+.6&&b.top>=-.6&&b.bottom<=innerHeight+.6});
      }
      return {records,coarse:matchMedia('(any-pointer:coarse)').matches,overflow:document.documentElement.scrollWidth-innerWidth};
    });
    assert.equal(result.coarse,hasTouch);assert.equal(result.records.length,surface==='knowledge'?3:1);
    for(const row of result.records)if(!row.center||!row.inside||(hasTouch&&(row.height<44||row.width<44||!row.fixed)))failures.push({surface,...row});
    if(result.overflow>1)failures.push({surface,overflow:result.overflow});
  }
  assert.deepEqual(failures,[],JSON.stringify(failures));assert.deepEqual(requests,[]);
});
