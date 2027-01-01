// Native inert JSON-code reading order. Fictional fixed schema strings only.
// No application boot, tools, user data, network, or actions.
const {before,after,test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path');
const {chromium,webkit}=require('playwright-core');
const css=['style','apps'].map(name=>fs.readFileSync(path.resolve(__dirname,'../portal/'+name+'.css'),'utf8')).join('\n');
const W=process.env.STUDIO_STATIC_WEBKIT==='1';
let browser;
before(async()=>browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
const samples=[
  JSON.stringify({number:-123.45,list:[1,23],nested:{code:"AB-12"}},null,2),
  JSON.stringify({label:"עברית",text:"العربية",count:25},null,2)
];
for(const width of [320,1180])for(const scale of [1,3])for(const kind of ['panel','card'])
test('JSON source reading order '+[width,scale,kind].join(' '),async t=>{
 const p=await browser.newPage({viewport:{width,height:1600},offline:true,serviceWorkers:'block',reducedMotion:'reduce'});
 t.after(()=>p.close());
 const requests=[];await p.route('**/*',r=>{requests.push(r.request().url());return r.abort()});
 await p.setContent('<!doctype html><html dir="ltr"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'<\/style><main style="padding:12px"><section class="ap-'+kind+'" style="max-width:460px"><div class="ap-result"><p class="ap-answer">Example</p><details class="ap-json" open><summary>View JSON</summary><pre></pre></details></div></section></main></html>');
 const pre=p.locator('pre');
 const measure=(sample,dir)=>pre.evaluate((el,{sample,dir,scale})=>{
   document.documentElement.dir=dir;el.textContent=sample;
   el.style.fontSize=13*scale+'px';
   const t=el.firstChild,r=new Range(),glyphs=[];
   for(let i=0;i<t.length;i++){
     if(/\s/u.test(t.data[i]))continue;
     r.setStart(t,i);r.setEnd(t,i+1);
     const g=r.getBoundingClientRect(),box=el.getBoundingClientRect();
     glyphs.push({i,c:t.data[i],x:g.x,y:g.y,w:g.width,h:g.height,
       hit:el.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2)),
       inside:g.width>0&&g.height>0&&g.left>=box.left-.6&&g.right<=box.right+.6&&g.left>=0&&g.right<=innerWidth});
   }
   const lines=[];
   for(const g of glyphs){
     const l=lines.find(l=>Math.abs(l[0].y-g.y)<.5);
     if(l)l.push(g);else lines.push([g]);
   }
   lines.sort((a,b)=>a[0].y-b[0].y);
   return {order:lines.map(l=>l.slice().sort((a,b)=>a.x-b.x).map(g=>g.i)),
     visual:lines.map(l=>l.slice().sort((a,b)=>a.x-b.x).map(g=>g.c).join('')),
     logical:lines.map(l=>l.slice().sort((a,b)=>a.i-b.i).map(g=>g.c).join('')),
     glyphs:glyphs.length,hit:glyphs.filter(g=>g.hit).length,inside:glyphs.filter(g=>g.inside).length,
     source:el.textContent,doc:document.documentElement.scrollWidth,
     direction:getComputedStyle(el).direction,headingDirection:getComputedStyle(el.previousElementSibling).direction};
 },{sample,dir,scale});
 const mismatches=[];
 for(const [i,sample] of samples.entries()){
   const reference=await measure(sample,'ltr'),actual=await measure(sample,'rtl');
   for(const m of [reference,actual]){
     assert.equal(m.source,sample);assert.equal(m.hit,m.glyphs);assert.equal(m.inside,m.glyphs);assert.ok(m.doc<=width);
   }
   if(i===0)assert.deepEqual(reference.visual,reference.logical,'Ordinary ASCII reference is physically left to right');
   assert.equal(actual.headingDirection,'rtl','Only code changes direction');
   console.log('JSON_SOURCE_DIRECTION',JSON.stringify({width,scale,kind,i,reference:reference.visual,actual:actual.visual,glyphs:actual.glyphs}));
   if(JSON.stringify(actual.order)!==JSON.stringify(reference.order)||actual.direction!=='ltr')mismatches.push(i);
 }
 assert.deepEqual(mismatches,[],'Exact code punctuation and mixed text order agree with native LTR reference');
 assert.deepEqual(requests,[]);
});
