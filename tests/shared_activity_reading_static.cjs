// Static authored panel shape plus fictional text rows; no app or real records.
const {before,after,test}=require('node:test');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {chromium}=require('playwright-core');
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
        return {text:el.textContent,chars,full,hit,lines:lines.size};
      });
      const box=row.getBoundingClientRect();
      return {readings,height:box.height,width:box.width};
    });
    return {rows,doc:document.documentElement.scrollWidth,viewport:innerWidth};
  },scale);
  assert.equal(result.rows.length,2);
  for(const row of result.rows){
    assert.deepEqual(row.readings.slice(0,2).map(r=>r.text),['Fictional reading update','Sample reference note']);
    for(const label of row.readings)assert.ok(label.chars>0&&label.full===label.chars&&label.hit===label.chars,JSON.stringify({row,label}));
    // A short title must not degenerate into one or two characters per line.
    assert.ok(row.readings[0].lines<=8,JSON.stringify(row));
  }
  assert.ok(result.doc<=result.viewport+1,JSON.stringify(result));assert.deepEqual(requests,[]);
});
