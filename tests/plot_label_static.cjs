// Passive native numeric-label layout; fixed fictional text and SVG only.
// No application, chart computation, real data, action, or network request.
const {before,after,test}=require('node:test');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {chromium}=require('playwright-core');
const css=['style','apps'].map(name=>fs.readFileSync(path.resolve(__dirname,'../portal/'+name+'.css'),'utf8')).join('\n');
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(()=>browser?.close());
const ordinary=['+123.45','-123.45'],long=['+123456789012345.67890123456789','-123456789012345.67890123456789'];
const scientific=['+1.7976931348623157e+308','-1.7976931348623157e+308'];
for(const width of [280,296,320,480])for(const scale of [1,2,3])for(const inherited of [true,false])for(const forcedColors of ['none','active'])
test('Plot numeric labels '+width+'px '+scale+'× '+(inherited?'range':'label')+' '+forcedColors,async t=>{
  const page=await browser.newPage({viewport:{width:Math.max(320,width),height:340},offline:true,serviceWorkers:'block',forcedColors});
  t.after(()=>page.close());
  const requests=[];await page.route('**/*',route=>{requests.push(route.request().url());return route.abort();});
  await page.setContent('<!doctype html><html lang="en"><meta name=viewport content="width=device-width,initial-scale=1"><style>'+css+'</style><section class="ap-panel" style="width:'+width+'px"><div class="ap-result"><div class="ap-series"><div class="ap-plot" aria-hidden="true"><div class="ap-range"><span></span><span></span></div><svg viewBox="0 0 300 100" preserveAspectRatio="none"><polyline stroke="currentColor" vector-effect="non-scaling-stroke" points="4,20 150,50 296,80" stroke-width="2"/></svg></div><ol role="list" aria-label="3 values in order"><li></li><li>0</li><li></li></ol></div></div></section></html>');
  const measure=async labels=>page.evaluate(({labels,scale,inherited})=>{
    const row=document.querySelector('.ap-plot'),axis=row.querySelector('.ap-range'),svg=row.querySelector('svg'),spans=[...axis.children],items=[...document.querySelectorAll('.ap-series li')];
    spans.forEach((el,i)=>{el.textContent=labels[i];});
    items[0].textContent=labels[1];items[2].textContent=labels[0];
    const nodes=inherited?[axis]:spans;
    nodes.forEach(el=>el.style.fontSize=12*scale+'px');
    const box=el=>el.getBoundingClientRect(),plot=box(row),chart=box(svg),range=box(axis);
    const readings=spans.map(el=>{
      const bounds=box(el),node=el.firstChild,lines=new Set(),rects=[];
      for(let i=0;i<node.length;i++){
        const r=new Range();r.setStart(node,i);r.setEnd(node,i+1);
        const g=r.getBoundingClientRect();rects.push(g);lines.add(Math.round(g.top*4)/4);
      }
      return {text:el.textContent,lines:lines.size,center:bounds.top+bounds.height/2,
        full:rects.every(g=>g.width>0&&g.height>0&&g.left>=bounds.left-.6&&g.right<=bounds.right+.6&&g.top>=bounds.top-.6&&g.bottom<=bounds.bottom+.6),
        chars:rects.length};
    });
    return {readings,plot:plot.width,chart:chart.width,chartTop:chart.top,chartBottom:chart.bottom,height:chart.height,range:range.width,
      gap:parseFloat(getComputedStyle(row).columnGap),doc:document.documentElement.scrollWidth,viewport:innerWidth,items:items.map(e=>e.textContent)};
  },{labels,scale,inherited});
  function common(result,labels){
    assert.deepEqual(result.readings.map(r=>r.text),labels);
    assert.deepEqual(result.items,[labels[1],'0',labels[0]]);
    for(const label of result.readings)assert.ok(label.full&&label.chars===label.text.length,JSON.stringify(label));
    assert.ok(result.doc<=result.viewport+1&&result.chart>=result.plot*.35&&
      Math.abs(result.chart+result.range+result.gap-result.plot)<1&&result.height>=72&&result.height<=110,JSON.stringify(result));
  }
  const normal=await measure(ordinary);common(normal,ordinary);
  for(const label of normal.readings){
    assert.equal(label.lines,1,JSON.stringify(normal));
    assert.ok(label.center>=normal.chartTop-.6&&label.center<=normal.chartBottom+.6,JSON.stringify(normal));
  }
  const extreme=await measure(long);common(extreme,long);
  assert.ok(extreme.readings.every(r=>r.lines>1),JSON.stringify(extreme));
  assert.equal(extreme.height,normal.height,'Long labels must not stretch the chart');
  // Keep the established half-plot chart allocation for extreme labels at
  // ordinary and twice-enlarged text, including a 270px plot. The seven-
  // character cap permits extra room only when the larger type needs it.
  const exponent=await measure(scientific);common(exponent,scientific);
  if(scale<=2)for(const result of [extreme,exponent])
    assert.ok(result.chart>=result.plot/2-result.gap-.6,JSON.stringify(result));
  assert.equal(exponent.height,normal.height);
  assert.deepEqual(requests,[]);
});
