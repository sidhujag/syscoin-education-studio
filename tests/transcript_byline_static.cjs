// Detached passive transcript typography, using neutral unconnected text.
// No application, real messages or individuals, actions, or requests.
const {before,after,test}=require('node:test');
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {chromium}=require('playwright-core');
const {rasterChange,restoredRaster}=require('./support/static_raster.cjs');
const css=fs.readFileSync(path.resolve(__dirname,'../portal/style.css'),'utf8');
let browser;
before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const width of [280,320,480,1180])for(const scale of [1,2,3])for(const dir of ['ltr','rtl'])for(const forcedColors of ['none','active'])
test('Transcript byline '+width+'px '+scale+'× '+dir+' '+forcedColors,async t=>{
  const p=await browser.newPage({viewport:{width,height:340},offline:true,serviceWorkers:'block',forcedColors});
  t.after(()=>p.close());const requests=[];await p.route('**/*',r=>{requests.push(r.request().url());return r.abort();});
  await p.setContent('<!doctype html><html lang="en" dir="'+dir+'"><meta name=viewport content="width=device-width,initial-scale=1"><style>'+css+'</style><section id="detail" style="position:static;width:100%;height:auto;max-height:none;max-width:none;padding:0;border:0;margin:0;display:block"><div id="chat" style="display:block;width:100%;padding:0"><section id="messages" style="display:block"><article class="message-post"><span class="post-face" aria-hidden="true">SM</span><header class="message-head"><div class="message-byline"><strong></strong><small>Human</small></div><time></time><span class="message-more" aria-hidden="true">…</span></header><p class="bubble">Fictional reading note.</p></article></section></div></section></html>');
  await p.evaluate(scale=>{const es=[...document.querySelectorAll('.message-head strong,.message-head small,.message-head time')];es.forEach(e=>e.style.fontSize=parseFloat(getComputedStyle(e).fontSize)*scale+'px');},scale);
  for(const {name,date} of [{name:'Sam Miller',date:'10:30 AM'},{name:'Fictional reading contributor',date:'Dec 28, 11:59 PM'}]){
    const measure=()=>p.evaluate(({name,date})=>{
      window.scrollTo(0,0);const head=document.querySelector('.message-head'),role=head.querySelector('small'),author=head.querySelector('strong'),time=head.querySelector('time'),more=head.querySelector('.message-more'),body=document.querySelector('.bubble');
      author.textContent=name;time.textContent=date;
      const h=head.getBoundingClientRect(),m=more.getBoundingClientRect(),b=body.getBoundingClientRect(),bounds=r=>({left:r.left,right:r.right,top:r.top,bottom:r.bottom,width:r.width,height:r.height});
      const contained=(r,x)=>r.left>=x.left-.6&&r.right<=x.right+.6&&r.top>=x.top-.6&&r.bottom<=x.bottom+.6;
      const overlap=(a,b)=>Math.min(a.right,b.right)>Math.max(a.left,b.left)+.6&&Math.min(a.bottom,b.bottom)>Math.max(a.top,b.top)+.6;
      const rows=[author,role,time].map(el=>{
        const e=el.getBoundingClientRect(),node=el.firstChild,glyphs=[];
        for(let i=0;i<node.length;i++)if(!/\s/.test(node.data[i])){
          const r=new Range();r.setStart(node,i);r.setEnd(node,i+1);glyphs.push(bounds(r.getBoundingClientRect()));
        }
        return {text:el.textContent,glyphs,contained:glyphs.every(g=>g.width>0&&g.height>0&&contained(g,e)&&contained(g,h)),
          lines:new Set(glyphs.map(g=>Math.round(g.top*4)/4)).size};
      });
      const separate=rows.every((row,i)=>row.glyphs.every(g=>!overlap(g,m)&&rows.slice(i+1).every(other=>other.glyphs.every(x=>!overlap(g,x)))));
      const rr=new Range();rr.selectNodeContents(body);
      body.scrollIntoView({block:'center'});const bodyGlyphs=[...rr.getClientRects()].filter(r=>r.width>0&&r.height>0);
      const reached=bodyGlyphs.length>0&&bodyGlyphs.every(r=>r.top>=-.6&&r.bottom<=innerHeight+.6&&r.left>=-.6&&r.right<=innerWidth+.6);
      return {rows,separate,bodySeparate:b.top>=h.bottom-.6,reached,doc:document.documentElement.scrollWidth,viewport:innerWidth};
    },{name,date});
    const result=await measure();
    assert.deepEqual(result.rows.map(r=>r.text),[name,'Human',date]);
    for(const row of result.rows)assert.ok(row.glyphs.length>0&&row.contained,JSON.stringify({name,date,row}));
    assert.equal(result.rows[1].lines,1,'Role label remains intact');
    assert.ok(result.separate&&result.bodySeparate&&result.reached&&result.doc<=result.viewport+1,JSON.stringify({name,date,result}));
    if(width===320&&scale===3){
      const head=p.locator('.message-head'),role=head.locator('small'),shot=()=>head.screenshot({animations:'disabled',scale:'css'});
      const before=await shot();await role.evaluate(e=>e.style.visibility='hidden');
      const hidden=await rasterChange(p,before,await shot());
      await role.evaluate(e=>e.style.removeProperty('visibility'));
      assert.ok(hidden.sameSize&&!hidden.alphaChanged&&hidden.changed>30&&hidden.maxRGB>32,JSON.stringify(hidden));
      restoredRaster(await rasterChange(p,before,await shot()));
    }
    if(width===320&&scale===3&&dir==='ltr'&&forcedColors==='none'&&name==='Fictional reading contributor'){
      const body=p.locator('.bubble');
      await body.evaluate(e=>{e.style.minHeight=e.getBoundingClientRect().height+'px';e.style.setProperty('font-size','0px','important');});
      const hidden=await measure();
      assert.equal(await body.textContent(),'Fictional reading note.');
      assert.deepEqual(hidden.rows,result.rows);
      assert.ok(hidden.separate&&hidden.bodySeparate&&hidden.doc<=hidden.viewport+1,JSON.stringify(hidden));
      assert.equal(hidden.reached,false,'Missing fictional body glyphs must fail reachability');
    }
  }
  assert.deepEqual(requests,[]);
});
