// Static authored panel shape plus fictional text rows; no app or real records.
const {before,after,test}=require('node:test');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {chromium}=require('playwright-core');
const {rasterChange,restoredRaster}=require('./support/static_raster.cjs');
const css=fs.readFileSync(path.resolve(__dirname,'../portal/style.css'),'utf8');
const sample=(avatar,age)=>'<div class="lineitem">'+(avatar?'<span class="avatar" aria-hidden="true">F</span>':'')+
  '<div class="copy"><strong>Fictional reading update</strong><small>Sample reference note</small></div><small>'+age+'</small></div>';
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(()=>browser?.close());
for(const width of [390,391,750,751,1180])for(const scale of [1,2,3])for(const dir of ['ltr','rtl'])
test('Shared reading row '+width+'px '+scale+'× '+dir,async t=>{
  const page=await browser.newPage({viewport:{width,height:300},offline:true,serviceWorkers:'block'});
  t.after(()=>page.close());const requests=[];await page.route('**/*',route=>{requests.push(route.request().url());return route.abort();});
  await page.setContent('<!doctype html><html lang="en" dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><main class="shell"><section id="activity"><div class="columns" id="shared-activity"><section class="panel"><h2>Recent activity</h2><p>Fictional shared reading examples.</p><div>'+sample(true,'12m ago')+'</div></section><section class="panel"><h2>Projects &amp; cases</h2><p>Fictional reading examples.</p><div>'+sample(false,'12 min ago')+'</div></section></div></section></main></html>');
  const result=await page.evaluate(scale=>{
    const sizes=[...document.querySelectorAll('*')].filter(e=>e instanceof HTMLElement).map(e=>[e,parseFloat(getComputedStyle(e).fontSize)]);
    for(const [e,size] of sizes)e.style.setProperty('font-size',size*scale+'px','important');
    const rows=[...document.querySelectorAll('.lineitem')].map(row=>{
      const labels=[...row.querySelectorAll('.copy strong,.copy small, :scope>small')];
      const readings=labels.map(el=>{
        const node=el.firstChild,lines=new Set();let chars=0,full=0,hit=0;
        const range=new Range();range.selectNodeContents(el);
        const first=range.getClientRects()[0],bounds=el.getBoundingClientRect();
        const anchor=el.closest(".copy")?(getComputedStyle(el).direction==="rtl"?bounds.right-first.right:first.left-bounds.left):null;
        for(let i=0;i<node.length;i++){
          if(/\s/.test(node.data[i]))continue;
          const r=new Range();r.setStart(node,i);r.setEnd(node,i+1);
          let g=r.getBoundingClientRect();lines.add(Math.round((g.top+scrollY)*4)/4);chars++;
          window.scrollBy(g.x+g.width/2-innerWidth/2,g.y+g.height/2-innerHeight/2);
          g=r.getBoundingClientRect();const b=el.getBoundingClientRect();
          if(g.width>0&&g.height>0&&g.left>=b.left-.6&&g.right<=b.right+.6)full++;
          const at=document.elementFromPoint(g.x+g.width/2,g.y+g.height/2);
          if(at&&(at===el||el.contains(at)))hit++;
        }
        return {text:el.textContent,chars,full,hit,lines:lines.size,anchor};
      });
      const box=row.getBoundingClientRect();
      return {readings,height:box.height,width:box.width};
    });
    return {rows,doc:document.documentElement.scrollWidth,viewport:innerWidth};
  },scale);
  assert.equal(result.rows.length,2);
  for(const [i,row] of result.rows.entries()){
    assert.deepEqual(row.readings.map(r=>r.text),['Fictional reading update','Sample reference note',['12m ago','12 min ago'][i]]);
    for(const label of row.readings)assert.ok(label.chars>0&&label.full===label.chars&&label.hit===label.chars&&(label.anchor===null||Math.abs(label.anchor)<=1),JSON.stringify({row,label}));
    // A short title must not degenerate into one or two characters per line.
    assert.ok(row.readings[0].lines<=8,JSON.stringify(row));
  }
  assert.ok(result.doc<=result.viewport+1,JSON.stringify(result));
  for(const [i,label] of (await page.locator('.lineitem .copy strong,.lineitem .copy small,.lineitem>small').all()).entries()){
    await label.scrollIntoViewIfNeeded();
    const shot=()=>label.screenshot({animations:'disabled',scale:'css'});
    const painted=c=>c.sameSize&&!c.alphaChanged&&c.changed>3&&c.maxRGB>32;
    const ink=async()=>{
      const before=await shot(),prior=await label.evaluate(e=>{const old=e.style.cssText;e.style.setProperty('-webkit-text-fill-color','transparent','important');return old;});
      try{return await rasterChange(page,before,await shot());}
      finally{await label.evaluate((e,old)=>e.style.cssText=old,prior);}
    };
    const before=await shot(),change=await ink();assert.ok(painted(change),JSON.stringify({i,change}));
    restoredRaster(await rasterChange(page,before,await shot()));
    if(width===390&&scale===1&&dir==='ltr'){
      await label.evaluate(e=>e.style.setProperty('opacity','0','important'));
      const absent=await ink();assert.ok(!painted(absent),'Invisible label must fail paint oracle');restoredRaster(absent);
      await label.evaluate(e=>e.style.removeProperty('opacity'));restoredRaster(await rasterChange(page,before,await shot()));
      const prior=await label.evaluate(e=>{
        const old=e.style.cssText;
        e.style.setProperty('-webkit-text-fill-color','transparent','important');
        e.style.setProperty('background-color','#d0e0f0','important');
        return old;
      });
      try{
        const backgroundOnly=await ink();
        assert.ok(!painted(backgroundOnly),'Solid background without text must fail paint oracle');
        restoredRaster(backgroundOnly);
      }finally{await label.evaluate((e,old)=>e.style.cssText=old,prior);}
      restoredRaster(await rasterChange(page,before,await shot()));
    }
  }
  assert.deepEqual(requests,[]);
});
