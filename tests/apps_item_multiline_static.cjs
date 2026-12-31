// Neutral detached scalar list marker/text separation. Fictional labels only;
// no application, real records, requests or actions.
const {before,after,test}=require('node:test');
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {chromium,webkit}=require('playwright-core');
const css=['style.css','apps.css'].map(f=>fs.readFileSync(path.join(__dirname,'../portal',f),'utf8')).join('\n');
const useW=process.env.STUDIO_STATIC_WEBKIT==='1';let browser;
before(async()=>browser=await(useW?webkit:chromium).launch(useW?{}:{executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
const samples=[[['Example 42!','ltr'],['مرحبا 42!','rtl'],['שלום 42!','rtl']],[['مرحبا 42!','rtl'],['Example 42!','ltr'],['123 (45%)','ltr']],[['123 (45%)','ltr'],['Hello 42!','ltr'],['اختبار!','rtl']],[['Title 42!','ltr']]];
for(const width of [320,480])for(const scale of [1,3])for(const outer of ['ltr','rtl'])
test('Scalar list authored paragraph order '+width+'px '+scale+'× '+outer,async t=>{
  const page=await browser.newPage({viewport:{width,height:640},offline:true,serviceWorkers:'block'});t.after(()=>page.close());
  const requests=[];await page.route('**/*',r=>{requests.push(r.request().url());return r.abort();});
  await page.setContent('<!doctype html><html dir="'+outer+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><section class="ap-panel" style="position:absolute;left:0;top:0;width:'+width+'px"><div class="ap-result"><ul class="ap-items"><li><span class="ap-item-text"></span></li></ul></div></section>');
  await page.locator('.ap-items').evaluate((e,s)=>e.style.fontSize=14*s+'px',scale);
  for(const sample of samples){
   const result=await page.evaluate(sample=>{
    const li=document.querySelector('.ap-items>li'),span=li.firstElementChild;span.textContent=sample.map(x=>x[0]).join('\n');
    const bidi=getComputedStyle(span).unicodeBidi,liBidi=getComputedStyle(li).unicodeBidi,liDir=getComputedStyle(li).direction,display=getComputedStyle(span).display;
    function measure(nodes){const q=new Range(),b=li.getBoundingClientRect(),glyphs=[];let offset=0;
      for(const n of nodes){for(let i=0;i<n.length;i++){if(/\s/u.test(n.data[i]))continue;q.setStart(n,i);q.setEnd(n,i+1);
        // WebKit can return a zero-width rect for the preceding line boundary.
        // Only the one positive glyph rectangle is a physical character box.
        const rs=[...q.getClientRects()].filter(g=>g.width>0&&g.height>0);if(rs.length!==1)throw Error('Missing or ambiguous glyph');const g=rs[0];glyphs.push({i:offset+i,x:g.x-b.x,y:g.y-b.y,w:g.width,h:g.height});}offset+=n.length+1;}
      const order=glyphs.slice().sort((a,b)=>Math.abs(a.y-b.y)>.5?a.y-b.y:a.x-b.x||a.i-b.i).map(g=>g.i);
      return {order,glyphs,box:[b.width,b.height],spill:document.documentElement.scrollWidth-innerWidth};}
    const actual=measure([span.firstChild]),labels=[];
    // Independent native explicit paragraph directions, physical left alignment
    // same as the existing scalar result reader, not a marker reference.
    for(const [value,dir] of sample){const line=document.createElement('span');line.style.display='block';line.style.textAlign='left';line.dir=dir;line.textContent=value;labels.push(line);}
    li.replaceChildren(...labels);const reference=measure(labels.map(e=>e.firstChild));li.replaceChildren(span);
    return {bidi,liBidi,liDir,display,actual,reference,restored:measure([span.firstChild]),text:li.textContent};
   },sample);
   assert.equal(result.text,sample.map(x=>x[0]).join('\n'));
   assert.equal(result.bidi,'plaintext','Authored paragraph direction remains on the scalar text');
   assert.notEqual(result.liBidi,'plaintext','Native marker chrome must not inherit authored plaintext paragraph direction');
   assert.equal(result.liDir,outer,'Logical list marker direction follows surrounding UI');assert.equal(result.display,'inline','Block wrappers can still move WebKit native markers');
   assert.ok(result.actual.glyphs.length>0&&result.actual.spill<=1,'No clipped list/document overflow');
   assert.deepEqual(result.actual.order,result.reference.order,'Each authored paragraph agrees with explicit native direction');
   assert.deepEqual(result.actual.box,result.reference.box,'No row size regression');
   assert.deepEqual(result.restored,result.actual,'Exact authored text and layout restored');
  }
  assert.deepEqual(requests,[]);
});
