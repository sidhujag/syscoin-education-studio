// Fictional static article prose only. No app, actual records, requests or operations.
const {before,after,test}=require('node:test');
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {chromium}=require('playwright-core');
const css=['style','apps'].map(f=>fs.readFileSync(path.resolve(__dirname,'../portal',f+'.css'),'utf8')).join('\n');
let browser;
before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
for(const width of [320,1180])for(const scale of [1,2])for(const variant of ['article','excerpt'])
for(const sample of [{text:'Hello 42!',rtl:false},{text:'שלום 42!',rtl:true},{text:'مرحبا 42!',rtl:true}])
test(`Static ${variant} paragraphs ${width}px ${scale}x ${sample.text}`,async t=>{
  const page=await browser.newPage({viewport:{width,height:760},offline:true,serviceWorkers:'block'});t.after(()=>page.close());
  const requests=[];await page.route('**/*',r=>{requests.push(r.request().url());return r.abort();});
  const content=variant==='article'?'<article class="ap-article"><h4>Fictional reading</h4><p id="prose"></p></article>':'<ol class="ap-records ap-articles"><li><h4>Fictional reading</h4><p id="prose"></p></li></ol>';
  await page.setContent('<!doctype html><html lang="en" dir="ltr"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'\nbody{margin:8px}</style><main class="ap-panel">'+content+'</main>');
  const result=await page.evaluate(({sample,scale})=>{
    const p=document.getElementById('prose'),lines=['English sample.',sample.text,'Again!'];p.textContent=lines.join('\n');
    if(scale===2)p.style.fontSize=parseFloat(getComputedStyle(p).fontSize)*2+'px';
    function measure(e,start,end){const n=e.firstChild,a=new Range(),b=new Range();a.setStart(n,start);a.setEnd(n,start+1);b.setStart(n,end-1);b.setEnd(n,end);const first=a.getBoundingClientRect(),last=b.getBoundingClientRect(),box=e.getBoundingClientRect();return {order:Math.sign(last.left+last.right-first.left-first.right),top:first.top,sameLine:Math.min(first.bottom,last.bottom)>Math.max(first.top,last.top)+.5,contained:[first,last].every(x=>x.left>=box.left-.5&&x.right<=box.right+.5)};}
    const results=[];let offset=0;
    for(let i=0;i<lines.length;i++){const line=lines[i],actual=measure(p,offset,offset+line.length),control=p.cloneNode(false);control.removeAttribute('id');control.dir=i===1&&sample.rtl?'rtl':'ltr';control.style.unicodeBidi='normal';control.textContent=line;p.after(control);const expected=measure(control,0,line.length);control.remove();results.push({actual,expected});offset+=line.length+1;}
    return {text:p.textContent,whiteSpace:getComputedStyle(p).whiteSpace,results};
  },{sample,scale});
  assert.equal(result.text,['English sample.',sample.text,'Again!'].join('\n'));assert.equal(result.whiteSpace,'pre-wrap');
  for(const [i,{actual,expected}] of result.results.entries()){
    assert.ok(actual.sameLine&&expected.sameLine&&actual.contained&&expected.contained);
    if(i)assert.ok(actual.top>result.results[i-1].actual.top,'authored newline survives');
    assert.equal(expected.order,i===1&&sample.rtl?-1:1,'explicit native direction control');
    assert.equal(actual.order,expected.order,'non-mirrored terminal punctuation follows each authored paragraph');
  }
  assert.deepEqual(requests,[]);
});
