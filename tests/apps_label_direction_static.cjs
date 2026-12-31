// Detached native reading direction of generic authored header/field labels.
// Fictional text only; no application, real data, actions or requests.
const {before,after,test}=require('node:test');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {chromium,webkit}=require('playwright-core');
const css=['style','apps'].map(n=>fs.readFileSync(path.resolve(__dirname,'../portal/'+n+'.css'),'utf8')).join('\n');
const useW=process.env.STUDIO_STATIC_WEBKIT==='1';let browser;
before(async()=>browser=await(useW?webkit:chromium).launch(useW?{}:{executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
const samples=[['Title 42!','ltr'],['Revenue (USD)','ltr'],['مرحبا 42!','rtl'],['שלום 42!','rtl'],['42!','ltr'],['123 (45%)','ltr']];
for(const width of [320,1180])for(const scale of [1,3])for(const outer of ['ltr','rtl'])
test('Authored header and field label reading order '+width+'px '+scale+'× '+outer,async t=>{
  const page=await browser.newPage({viewport:{width,height:500},offline:true,serviceWorkers:'block'});t.after(()=>page.close());
  const requests=[];await page.route('**/*',r=>{requests.push(r.request().url());return r.abort();});
  await page.setContent('<!doctype html><html dir="'+outer+'" lang="en"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><section class="ap-panel" style="width:'+width+'px"><div class="ap-result"><div class="ap-table-wrap"><div class="ap-table" tabindex="0"><table><thead><tr><th scope="col" id="column"></th><th scope="col">Sample</th></tr></thead><tbody><tr><td>42</td><td>Sample value</td></tr></tbody></table></div></div><dl class="ap-values"><dt id="field"></dt><dd>Fictional value</dd><dt>Sample</dt><dd>42</dd></dl></div></section>');
  await page.evaluate(scale=>{for(const e of [document.querySelector('#column'),document.querySelector('#field')])e.style.fontSize=parseFloat(getComputedStyle(e).fontSize)*scale+'px';},scale);
  for(const [label,dir] of samples){
    const result=await page.evaluate(({label,dir,outer})=>{
      const nodes=[document.querySelector('#column'),document.querySelector('#field')];nodes.forEach(e=>e.textContent=label);
      const measure=e=>{const n=e.firstChild,b=e.getBoundingClientRect(),glyphs=[],q=new Range();
        for(let i=0;i<n.length;i++)if(!/\s/.test(n.data[i])){q.setStart(n,i);q.setEnd(n,i+1);const g=q.getBoundingClientRect();glyphs.push({i,x:g.x-b.x,y:g.y-b.y,w:g.width,h:g.height});}
        const ordered=glyphs.slice().sort((a,b)=>Math.abs(a.y-b.y)>.5?a.y-b.y:a.x-b.x||a.i-b.i).map(g=>g.i);
        return {text:n.data,ordered,box:[b.width,b.height],edge:[Math.min(...glyphs.map(g=>g.x)),Math.max(...glyphs.map(g=>g.x+g.w))],positive:glyphs.length>0&&glyphs.every(g=>g.w>0&&g.h>0)};};
      return nodes.map(e=>{const actual=measure(e),style=e.getAttribute('style'),oldDir=e.getAttribute('dir');
        // Independent native explicit paragraph direction, retaining the
        // original physical table-column alignment rather than changing it.
        e.dir=dir;e.style.textAlign=e.tagName==='TH'?(outer==='rtl'?'right':'left'):'left';
        const reference=measure(e);
        if(oldDir===null)e.removeAttribute('dir');else e.setAttribute('dir',oldDir);
        if(style===null)e.removeAttribute('style');else e.setAttribute('style',style);
        return {tag:e.tagName,actual,reference,restored:measure(e)};});
    },{label,dir,outer});
    for(const {tag,actual,reference,restored} of result){
      assert.equal(actual.text,label);assert.equal(reference.text,label);assert.ok(actual.positive&&reference.positive);
      assert.deepEqual(actual.ordered,reference.ordered,tag+' visible glyph order for '+label);
      assert.ok(actual.box.every((v,i)=>Math.abs(v-reference.box[i])<=.6),tag+' exact native reference layout');
      // Explicit dir and plaintext may quantize a glyph edge differently in
      // WebKit; keep the physical alignment within one CSS pixel.
      assert.ok(actual.edge.every((v,i)=>Math.abs(v-reference.edge[i])<1),tag+' physical label alignment must stay in its original column');
      assert.deepEqual(restored,actual,'Reference direction and style restored');
    }
  }
  assert.deepEqual(requests,[]);
});
