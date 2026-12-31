// Detached native direction of fictional finite numeric chart labels.
// Source-shaped four-value chart markup, no computation from real data, app,
// actual actions, or requests.
const {before,after,test}=require('node:test');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {chromium,webkit}=require('playwright-core');
const css=['style','apps'].map(name=>fs.readFileSync(path.resolve(__dirname,'../portal/'+name+'.css'),'utf8')).join('\n');
const useW=process.env.STUDIO_STATIC_WEBKIT==='1';let browser;
before(async()=>browser=await(useW?webkit:chromium).launch(useW?{}:{executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
const samples=[[-123.45,-.5,0,123.45],[-Number.MAX_VALUE,-123.45,0,Number.MAX_VALUE]];
for(const width of [320,480,1180])for(const scale of [1,2,3])for(const dir of ['ltr','rtl'])
test('Plot finite number reading order '+width+'px '+scale+'× '+dir,async t=>{
  const page=await browser.newPage({viewport:{width,height:340},offline:true,serviceWorkers:'block'});
  t.after(()=>page.close());const requests=[];await page.route('**/*',route=>{requests.push(route.request().url());return route.abort();});
  await page.setContent('<!doctype html><html lang="en" dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><section class="ap-panel" style="width:'+width+'px"><div class="ap-result"><div class="ap-series"><div class="ap-plot" aria-hidden="true"><div class="ap-range"><span></span><span></span></div><svg viewBox="0 0 300 100" preserveAspectRatio="none"><polyline stroke="currentColor" points="4,96 100,60 200,40 296,4" stroke-width="2"/></svg></div><ol class="ap-items" role="list" aria-label="4 values in order"><li></li><li></li><li></li><li></li></ol></div></div></section></html>');
  await page.evaluate(scale=>{for(const e of document.querySelectorAll('.ap-range>span,.ap-series ol.ap-items>li'))e.style.fontSize=parseFloat(getComputedStyle(e).fontSize)*scale+'px';},scale);
  for(const sample of samples){
    const result=await page.evaluate(sample=>{
      const axis=[...document.querySelectorAll('.ap-range>span')],items=[...document.querySelectorAll('.ap-series ol.ap-items>li')];
      axis[0].textContent=String(Math.max(...sample));axis[1].textContent=String(Math.min(...sample));items.forEach((e,i)=>e.textContent=String(sample[i]));
      const nodes=[...axis,...items];
      const labels=nodes.map(el=>{
        const n=el.firstChild,b=el.getBoundingClientRect(),glyphs=[];
        for(let i=0;i<n.length;i++){
          const q=new Range();q.setStart(n,i);q.setEnd(n,i+1);const g=q.getBoundingClientRect();
          glyphs.push({c:n.data[i],x:g.x,y:g.y,w:g.width,h:g.height});
        }
        // The source strings are ASCII numeric values. Their sign and exponent
        // must stay in physical left-to-right order on each wrapped line.
        const order=glyphs.slice().sort((a,b)=>Math.abs(a.y-b.y)>.5?a.y-b.y:a.x-b.x).map(g=>g.c).join('');
        const style=getComputedStyle(el);
        return {text:n.data,order,count:glyphs.length,direction:style.direction,bidi:style.unicodeBidi,contained:glyphs.every(g=>g.w>0&&g.h>0&&g.x>=b.left-.6&&g.x+g.w<=b.right+.6&&g.y>=b.top-.6&&g.y+g.h<=b.bottom+.6)};
      });
      const plot=document.querySelector('.ap-plot').getBoundingClientRect(),chart=document.querySelector('.ap-plot svg').getBoundingClientRect();
      return {labels,plot:plot.width,chart:chart.width,height:chart.height,doc:document.documentElement.scrollWidth};
    },sample);
    assert.deepEqual(result.labels.map(x=>x.text),[String(Math.max(...sample)),String(Math.min(...sample)),...sample.map(String)]);
    for(const label of result.labels){
      assert.ok(label.contained&&label.count===label.text.length,JSON.stringify(label));
      assert.equal(label.order,label.text,'Physical numeric reading order');
      assert.equal(label.direction,'ltr','Each numeric label has explicit left-to-right direction');
      assert.equal(label.bidi,'isolate','The actual .ap-items list must not win with plaintext');
    }
    assert.ok(result.doc<=width+1&&result.chart>=result.plot*.35&&result.height>=72&&result.height<=110,JSON.stringify(result));
  }
  assert.deepEqual(requests,[]);
});
