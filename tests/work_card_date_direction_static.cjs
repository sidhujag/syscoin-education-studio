// Detached native paragraph direction of localized fictional card dates.
// No application, card retrieval, actual data, actions or requests.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {before,after,test}=require('node:test'),{chromium,webkit}=require('playwright-core');
const css=fs.readFileSync(path.resolve(__dirname,'../portal/style.css'),'utf8');
const source=fs.readFileSync(path.resolve(__dirname,'../portal/worklog.js'),'utf8');
assert.match(source,/const taskDateOptions=\{month:"short",day:"numeric",year:"numeric"\};/);
assert.ok(source.includes('head.append(node("span","",showKey?kind+" · "+card.key:kind),timestamp(card.updated))'));
const useW=process.env.STUDIO_STATIC_WEBKIT==='1';let browser;
before(async()=>browser=await(useW?webkit:chromium).launch(useW?{}:{executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
for(const width of [240,320,1180])for(const height of [180,640])for(const scale of [1,3])for(const outer of ['ltr','rtl'])
test('Localized card date reading direction '+width+'×'+height+' '+scale+'× '+outer,async t=>{
  const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:'block'});t.after(()=>p.close());
  const requests=[];await p.route('**/*',r=>{requests.push(r.request().url());return r.abort();});
  await p.setContent('<!doctype html><html dir="'+outer+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><dialog id="team-task" open><div id="team-task-work"><div class="task-page"><div class="task-cards"><button type="button" class="task-card"><div class="task-byline"><span>Task</span><time></time></div><strong>Fictional task</strong><div class="task-byline"><span class="task-state">In progress</span><span class="task-team">Example member</span></div></button></div></div></div></dialog>');
  const result=await p.evaluate(scale=>{
    const time=document.querySelector('time'),report=document.querySelector('.task-byline'),reader=document.querySelector('#team-task-work');report.style.fontSize=12*scale+'px';
    const options={month:'short',day:'numeric',year:'numeric',timeZone:'UTC'},instant=new Date(Date.UTC(2026,8,29,12));
    const texts=['Just now','59m ago','23h ago','6d ago',...['en-US','fr-FR','de-DE','ar','he','ja-JP','ru-RU'].map(locale=>instant.toLocaleDateString(locale,options))];
    function measure(){const n=time.firstChild,glyphs=[];for(const m of n.data.matchAll(/\S/gu)){if(/\p{Default_Ignorable_Code_Point}/u.test(m[0]))continue;const q=new Range();q.setStart(n,m.index);q.setEnd(n,m.index+m[0].length);const rs=[...q.getClientRects()].filter(r=>r.width>0&&r.height>0);if(rs.length!==1)throw Error('Missing or ambiguous date glyph');const g=rs[0];glyphs.push({i:m.index,x:g.x,y:g.y,w:g.width,h:g.height});}
      return {text:n.data,order:glyphs.slice().sort((a,b)=>Math.abs(a.y-b.y)>.5?a.y-b.y:a.x-b.x||a.i-b.i).map(g=>g.i),count:glyphs.length,documentWidth:document.documentElement.scrollWidth,readerOverflow:reader.scrollWidth-reader.clientWidth};}
    return texts.map(text=>{time.textContent=text;const actual=measure(),style=time.getAttribute('style'),dir=time.getAttribute('dir');
      // Independent native auto direction with explicit isolate instead of
      // the authored plaintext rule under test; same date, font and layout.
      time.dir='auto';time.style.unicodeBidi='isolate';const reference=measure();
      if(dir===null)time.removeAttribute('dir');else time.setAttribute('dir',dir);
      if(style===null)time.removeAttribute('style');else time.setAttribute('style',style);
      return {expected:text,actual,reference,restored:measure()};});
  },scale);
  console.log('DATE',JSON.stringify({width,height,scale,outer,bad:result.filter(x=>JSON.stringify(x.actual.order)!==JSON.stringify(x.reference.order)).map(x=>x.expected),total:result.length}));for(const {expected,actual,reference,restored} of result){assert.equal(actual.text,expected);assert.equal(reference.text,expected);assert.ok(actual.count>0&&actual.count===reference.count);assert.deepEqual(actual.order,reference.order,'Physical localized date reading order: '+expected);assert.ok(actual.documentWidth<=width+1&&actual.readerOverflow<=1,'Localized date introduces no horizontal spill');assert.deepEqual(restored,actual,'Reference direction and style restored');}
  assert.deepEqual(requests,[]);
});
