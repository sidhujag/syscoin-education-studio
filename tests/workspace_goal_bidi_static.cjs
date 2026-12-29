// Native direction of the authored passive goal preview, detached with
// fictional text only. No app, actual goal, controls activated, or requests.
const {before,after,test}=require('node:test');
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {chromium}=require('playwright-core');
const {rasterChange,restoredRaster}=require('./support/static_raster.cjs');
const portal=path.resolve(__dirname,'../portal'),css=['style.css','team-board.css'].map(f=>fs.readFileSync(path.join(portal,f),'utf8')).join('\n');
const source=fs.readFileSync(path.join(portal,'index.html'),'utf8');
const authored=source.match(/<div class="workspace-goal" id="workspace-goal" hidden>[\s\S]*?<\/div>/)?.[0];
assert.ok(authored,'authored detached goal preview must be present');
const markup=authored.replace('id="workspace-goal" hidden','id="workspace-goal"');
const samples=[{text:'مرحبا 42!',dir:'rtl'},{text:'שלום 42!',dir:'rtl'},{text:'Hello 42!',dir:'ltr'},{text:'42!',dir:'ltr'},{text:'123 (45%)',dir:'ltr'}];
let browser;
before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const width of [320,480,1180])for(const scale of [1,2,3])for(const outer of ['ltr','rtl'])for(const forcedColors of ['none','active'])for(const team of [false,true])
test('Workspace goal direction '+width+'px '+scale+'× '+outer+' '+forcedColors+' '+(team?'board':'inline'),async t=>{
  const p=await browser.newPage({viewport:{width,height:340},offline:true,serviceWorkers:'block',forcedColors});
  t.after(()=>p.close());const requests=[];await p.route('**/*',r=>{requests.push(r.request().url());return r.abort();});
  await p.setContent('<!doctype html><html lang="en" dir="'+outer+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><main class="shell">'+(team?'<section id="directory" class="team-operating">':'')+markup+(team?'</section>':'')+'</main></html>');
  await p.evaluate(scale=>{const nodes=[document.querySelector('.workspace-goal'),...document.querySelectorAll('.workspace-goal *')],sizes=nodes.map(e=>parseFloat(getComputedStyle(e).fontSize));nodes.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+'px');},scale);
  const goal=p.locator('#workspace-goal-text'),preview=p.locator('#workspace-goal'),original=await goal.getAttribute('dir');
  const measure=()=>p.evaluate(()=>{
    const e=document.querySelector('#workspace-goal-text'),p=e.parentElement,label=p.querySelector('strong'),link=document.querySelector('#workspace-goal-link'),n=e.firstChild;
    const box=r=>[r.x,r.y,r.width,r.height];
    const letters=[];for(let i=0;i<n.length;i++)if(!/\s/.test(n.data[i])){
      const q=new Range();q.setStart(n,i);q.setEnd(n,i+1);letters.push(box(q.getBoundingClientRect()));
    }
    const all=new Range();all.selectNodeContents(e);
    return {direction:getComputedStyle(e).direction,letters,lines:[...all.getClientRects()].map(box),goal:[...e.getClientRects()].map(box),
      paragraph:box(p.getBoundingClientRect()),label:box(label.getBoundingClientRect()),link:box(link.getBoundingClientRect()),
      text:e.textContent,labelText:label.textContent,linkText:link.textContent,doc:document.documentElement.scrollWidth,viewport:innerWidth};
  });
  for(const sample of samples){
    await goal.evaluate((e,text)=>{e.textContent=text;},sample.text);
    const actual=await measure();
    const witness=width===320&&scale===2&&sample.text.startsWith('م');
    const shot=()=>preview.screenshot({animations:'disabled',scale:'css'}),before=witness?await shot():null;
    await goal.evaluate((e,dir)=>e.setAttribute('dir',dir),sample.dir);
    const reference=await measure();
    // An independent native explicit-direction span is the layout reference,
    // including wrapped/clamped previews and the standard LTR neutral fallback.
    assert.equal(reference.direction,sample.dir);
    assert.equal(actual.text,sample.text);assert.equal(actual.labelText,'Shared goal');assert.equal(actual.linkText,'View goal');
    assert.ok(actual.letters.length>0&&actual.letters.every(r=>r[2]>0&&r[3]>0)&&actual.doc<=actual.viewport+1,JSON.stringify(actual));
    assert.deepEqual(actual,reference,'Automatic and explicit native reading directions agree for '+sample.text);
    if(witness)restoredRaster(await rasterChange(p,before,await shot()));
    await goal.evaluate((e,dir)=>{if(dir===null)e.removeAttribute('dir');else e.setAttribute('dir',dir);},original);
    if(witness)restoredRaster(await rasterChange(p,before,await shot()));
  }
  assert.equal(await goal.getAttribute('dir'),original,'The authored direction is restored after each native reference');
  assert.deepEqual(requests,[]);
});
