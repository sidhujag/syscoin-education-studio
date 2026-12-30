// Detached authored workspace stat labels and their initial dash placeholders.
// No application, live counts, data, actions or requests.
const {before,after,test}=require('node:test');
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {chromium}=require('playwright-core');
const {rasterChange,restoredRaster}=require('./support/static_raster.cjs');
const css=fs.readFileSync(path.resolve(__dirname,'../portal/style.css'),'utf8');
let browser;
before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const width of [280,320,375,480,560,1180])for(const scale of [1,2,3])for(const dir of ['ltr','rtl'])for(const forcedColors of ['none','active'])
test('Workspace stat text '+width+'px '+scale+'× '+dir+' '+forcedColors,async t=>{
  const p=await browser.newPage({viewport:{width,height:340},offline:true,serviceWorkers:'block',forcedColors});
  t.after(()=>p.close());const requests=[];await p.route('**/*',r=>{requests.push(r.request().url());return r.abort();});
  for(const mode of ['subtree','labels']){
    const panel=mode==='subtree'?'team':'activity';
    await p.setContent('<!doctype html><html lang="en" dir="'+dir+'"><meta name=viewport content="width=device-width,initial-scale=1"><style>'+css+'</style><main class="shell"><section id="workspace"><div class="intro"><div><div class="tag">Connecting</div><div class="row workspace-heading"><h1 id="heading">The team</h1></div></div><div class="stats"><div><span>Members</span><strong>–</strong></div><div><span>Working now</span><strong>–</strong></div></div></div><section id="'+panel+'"></section></section></main></html>');
    const result=await p.evaluate(({mode,scale})=>{
      const nodes=[...document.querySelectorAll(mode==='subtree'?'.stats,.stats *':'.stats span,.stats strong')],sizes=nodes.map(e=>parseFloat(getComputedStyle(e).fontSize));
      nodes.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+'px');
      const stats=document.querySelector('.stats'),area=stats.getBoundingClientRect(),rect=r=>({left:r.left,right:r.right,top:r.top,bottom:r.bottom,width:r.width,height:r.height});
      // Font ascent/descent rectangles can exceed the CSS line box even when
      // the visible dash/label is intact; horizontal allocation is the invariant.
      const contained=(g,b)=>g.left>=b.left-.6&&g.right<=b.right+.6;
      const overlap=(a,b)=>Math.min(a.right,b.right)>Math.max(a.left,b.left)+.6&&Math.min(a.bottom,b.bottom)>Math.max(a.top,b.top)+.6;
      const rows=[...stats.querySelectorAll('span,strong')].map(e=>{
        const n=e.firstChild,b=e.getBoundingClientRect(),letters=[],lines=new Map();
        for(let i=0;i<n.length;i++){
          const q=new Range();q.setStart(n,i);q.setEnd(n,i+1);const g=q.getBoundingClientRect();
          const line=Math.round(g.top*4)/4;
          lines.set(line,(lines.get(line)||'')+n.data[i]);
          if(!/\s/.test(n.data[i]))letters.push(rect(g));
        }
        return {text:e.textContent,letters,inside:letters.every(g=>g.width>0&&g.height>0&&contained(g,b)&&contained(g,area)),
          lines:[...lines.values()].map(s=>s.trim()).filter(Boolean),region:{left:Math.floor(b.left-area.left)-2,right:Math.ceil(b.right-area.left)+2,top:Math.floor(b.top-area.top)-2,bottom:Math.ceil(b.bottom-area.top)+2}};
      });
      const separate=rows.every((r,i)=>r.letters.every(g=>rows.slice(i+1).every(other=>other.letters.every(x=>!overlap(g,x)))));
      return {rows,separate,doc:document.documentElement.scrollWidth,viewport:innerWidth};
    },{mode,scale});
    assert.deepEqual(result.rows.map(r=>r.text),['Members','–','Working now','–']);
    for(const row of result.rows)assert.ok(row.letters.length>0&&row.inside,JSON.stringify({mode,row}));
    assert.deepEqual(result.rows[0].lines,['Members'],'Keep the authored word intact');
    assert.ok(result.rows[2].lines.every(l=>['Working now','Working','now'].includes(l)),JSON.stringify(result.rows[2]));
    assert.ok(result.separate&&result.doc<=result.viewport+1,JSON.stringify(result));
    if((width===320&&scale===3)||(width===480&&scale===2)){
      const stats=p.locator('.stats'),labels=stats.locator('span,strong'),shot=()=>stats.screenshot({animations:'disabled',scale:'css'});
      for(let i=0;i<4;i++){
        const label=labels.nth(i),before=await shot();await label.evaluate(e=>e.style.visibility='hidden');
        const change=await rasterChange(p,before,await shot(),result.rows[i].region);
        await label.evaluate(e=>e.style.removeProperty('visibility'));
        // Dash ink can extend past the serif line box. Retain the exact
        // label bounds check, but verify each isolated dash's paint directly.
        const painted=c=>c.sameSize&&!c.alphaChanged&&(i%2?c.changed>3&&c.insideMaxRGB>32:c.insideChanged>30&&c.insideMaxRGB>32&&c.outsideMaxRGB<=2);
        assert.ok(painted(change),JSON.stringify({mode,label:i,change}));
        restoredRaster(await rasterChange(p,before,await shot()));
        if(i===1&&width===320&&scale===3&&dir==='ltr'&&forcedColors==='none'&&mode==='subtree'){
          await label.evaluate(e=>e.style.opacity='0');const invisible=await shot();
          await label.evaluate(e=>e.style.visibility='hidden');
          const absent=await rasterChange(p,invisible,await shot(),result.rows[i].region);
          assert.ok(!painted(absent),'An invisible dash must fail the paint oracle');
          restoredRaster(absent);
          await label.evaluate(e=>{e.style.removeProperty('opacity');e.style.removeProperty('visibility');});
          restoredRaster(await rasterChange(p,before,await shot()));
        }
      }
    }
  }
  assert.deepEqual(requests,[]);
});
