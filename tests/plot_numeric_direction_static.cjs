// Detached native bidirectional ordering of fixed fictional signed numbers.
// No application, chart computation, real data, actions, or requests.
const {before,after,test}=require('node:test');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {chromium,webkit}=require('playwright-core');
const css=['style','apps'].map(name=>fs.readFileSync(path.resolve(__dirname,'../portal/'+name+'.css'),'utf8')).join('\n');
const useW=process.env.STUDIO_STATIC_WEBKIT==='1';let browser;
before(async()=>browser=await(useW?webkit:chromium).launch(useW?{}:{executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
const samples=[['+123.45','-123.45'],['+1.7976931348623157e+308','-1.7976931348623157e+308']];
for(const width of [320,480,1180])for(const scale of [1,2,3])for(const dir of ['ltr','rtl'])
test('Plot signed number reading order '+width+'px '+scale+'× '+dir,async t=>{
  const page=await browser.newPage({viewport:{width,height:340},offline:true,serviceWorkers:'block'});
  t.after(()=>page.close());const requests=[];await page.route('**/*',route=>{requests.push(route.request().url());return route.abort();});
  await page.setContent('<!doctype html><html lang="en" dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><section class="ap-panel" style="width:'+width+'px"><div class="ap-result"><div class="ap-series"><div class="ap-plot" aria-hidden="true"><div class="ap-range"><span></span><span></span></div><svg viewBox="0 0 300 100" preserveAspectRatio="none"><polyline stroke="currentColor" points="4,20 150,50 296,80" stroke-width="2"/></svg></div><ol role="list" aria-label="3 values in order"><li></li><li>0</li><li></li></ol></div></div></section></html>');
  for(const sample of samples){
    const result=await page.evaluate(({sample,scale})=>{
      const axis=[...document.querySelectorAll('.ap-range>span')],items=[...document.querySelectorAll('.ap-series li')];
      axis[0].textContent=sample[0];axis[1].textContent=sample[1];items[0].textContent=sample[1];items[2].textContent=sample[0];
      const nodes=[...axis,...items];nodes.forEach(el=>el.style.fontSize=12*scale+'px');
      const labels=nodes.map(el=>{
        const n=el.firstChild,b=el.getBoundingClientRect(),glyphs=[];
        for(let i=0;i<n.length;i++){
          const q=new Range();q.setStart(n,i);q.setEnd(n,i+1);const g=q.getBoundingClientRect();
          glyphs.push({c:n.data[i],x:g.x,y:g.y,w:g.width,h:g.height});
        }
        // ASCII numeric strings should read left-to-right on each physical
        // line, even when the surrounding interface is right-to-left.
        const order=glyphs.slice().sort((a,b)=>Math.abs(a.y-b.y)>.5?a.y-b.y:a.x-b.x).map(g=>g.c).join('');
        return {text:n.data,order,count:glyphs.length,contained:glyphs.every(g=>g.w>0&&g.h>0&&g.x>=b.left-.6&&g.x+g.w<=b.right+.6)};
      });
      const plot=document.querySelector('.ap-plot').getBoundingClientRect(),chart=document.querySelector('.ap-plot svg').getBoundingClientRect();
      return {labels,plot:plot.width,chart:chart.width,height:chart.height,doc:document.documentElement.scrollWidth};
    },{sample,scale});
    assert.deepEqual(result.labels.map(x=>x.text),[sample[0],sample[1],sample[1],'0',sample[0]]);
    for(const label of result.labels){assert.ok(label.contained&&label.count===label.text.length,JSON.stringify(label));assert.equal(label.order,label.text,'Physical signed numeric reading order');}
    assert.ok(result.doc<=width+1&&result.chart>=result.plot*.35&&result.height>=72&&result.height<=110,JSON.stringify(result));
  }
  assert.deepEqual(requests,[]);
});
