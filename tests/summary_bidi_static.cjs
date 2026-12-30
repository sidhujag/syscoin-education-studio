// Native paragraph order in fictional, static result and card prose.
// No application initialization, real data, links, operations or requests.
const {before,after,test}=require('node:test');
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {chromium}=require('playwright-core');
const css=['style','apps'].map(f=>fs.readFileSync(path.join(__dirname,'../portal',f+'.css'),'utf8')).join('\n');
const lines=[{text:'مرحبا 42!',dir:'rtl'},{text:'שלום 42!',dir:'rtl'},{text:'Hello 42!',dir:'ltr'}];
let browser;
before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
for(const width of [320,1180])for(const scale of [1,2])for(const kind of ['answer','summary'])test(`Native summary prose ${width}px ${scale}x ${kind}`,async t=>{
  const p=await browser.newPage({viewport:{width,height:800},offline:true,serviceWorkers:'block'});t.after(()=>p.close());
  const requests=[];await p.route('**/*',r=>{requests.push(r.request().url());return r.abort()});
  await p.setContent('<!doctype html><html lang="en" dir="ltr"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><body><div class="ap-card"><div class="ap-result"><p class="ap-answer"></p></div><p class="ap-summary"></p><p class="ap-hint">Fictional neighboring label</p></div></body></html>');
  const output=await p.evaluate(({kind,scale,lines})=>{
    const e=document.querySelector('.ap-'+kind),text=lines.map(l=>l.text).join('\n');e.textContent=text;
    if(scale!==1)e.style.fontSize=parseFloat(getComputedStyle(e).fontSize)*scale+'px';
    function measure(el,start,length){
      const a=new Range(),z=new Range(),n=el.firstChild;a.setStart(n,start);a.setEnd(n,start+1);z.setStart(n,start+length-1);z.setEnd(n,start+length);
      const x=a.getBoundingClientRect(),y=z.getBoundingClientRect(),b=el.getBoundingClientRect();
      return {order:Math.sign(y.left+y.right-x.left-x.right),sameLine:Math.min(x.bottom,y.bottom)>Math.max(x.top,y.top)+.5,contained:[x,y].every(r=>r.left>=b.left-.5&&r.right<=b.right+.5&&r.top>=b.top-.5&&r.bottom<=b.bottom+.5),top:x.top};
    }
    let offset=0;const samples=[];
    for(const l of lines){
      const actual=measure(e,offset,l.text.length),control=e.cloneNode(false);control.dir=l.dir;control.style.unicodeBidi='normal';control.textContent=l.text;e.after(control);
      const expected=measure(control,0,l.text.length);control.remove();samples.push({actual,expected});offset+=l.text.length+1;
    }
    const s=getSelection(),r=new Range();r.selectNodeContents(e);s.removeAllRanges();s.addRange(r);const copy=s.toString();s.removeAllRanges();
    const c=getComputedStyle(e),h=document.querySelector('.ap-hint');
    const short={text:e.textContent,copy,whiteSpace:c.whiteSpace,clamp:c.webkitLineClamp,samples,neighbor:{text:h.textContent,bidi:getComputedStyle(h).unicodeBidi}};
    // The existing four-line card preview cap is deliberate. Exercise a
    // longer fictional sample against the same browser's original styling.
    if(kind==='summary'){
      const long=[...lines,...lines,lines[2]].map(l=>l.text).join('\n');
      e.textContent=long;const control=e.cloneNode(true);control.style.unicodeBidi='normal';e.after(control);
      const box=x=>({height:x.clientHeight,scrollHeight:x.scrollHeight,clamp:getComputedStyle(x).webkitLineClamp,text:x.textContent});
      short.preview={actual:box(e),control:box(control),long};control.remove();
    }
    return short;
  },{kind,scale,lines});
  const authored=lines.map(l=>l.text).join('\n');
  assert.equal(output.text,authored);assert.equal(output.copy,authored);assert.equal(output.whiteSpace,'pre-wrap');assert.equal(output.clamp,kind==='summary'?'4':'none');
  assert.equal(output.neighbor.text,'Fictional neighboring label');assert.notEqual(output.neighbor.bidi,'plaintext');
  if(kind==='summary'){
    assert.deepEqual(output.preview.actual,output.preview.control);
    assert.equal(output.preview.actual.text,output.preview.long);
    assert.ok(output.preview.actual.scrollHeight>output.preview.actual.height,'long preview retains the existing visible cap');
  }
  for(const [i,{actual,expected}] of output.samples.entries()){
    assert.ok(actual.sameLine&&actual.contained&&expected.sameLine&&expected.contained);
    if(i)assert.ok(actual.top>output.samples[i-1].actual.top);
    assert.equal(expected.order,lines[i].dir==='rtl'?-1:1);
    assert.equal(actual.order,expected.order,'terminal punctuation follows each authored paragraph');
  }
  assert.deepEqual(requests,[]);
});

// A full static reading card must expose every authored paragraph, rather
// than silently retaining the four-line preview cap.
const {rasterChange,restoredRaster}=require('./support/static_raster.cjs');
for(const width of [320,1180])for(const scale of [1,2])test(`Full summary preserves all authored paragraphs ${width}px ${scale}x`,async t=>{
  const p=await browser.newPage({viewport:{width,height:800},offline:true,serviceWorkers:'block'});t.after(()=>p.close());
  const requests=[];await p.route('**/*',r=>{requests.push(r.request().url());return r.abort()});
  await p.setContent('<!doctype html><html lang="en" dir="ltr"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><article class="ap-card" data-app-full="true"><p class="ap-summary"></p><p class="ap-hint">Fictional neighboring label</p></article>');
  const authored=[...lines,...lines,{text:'Final 42!',dir:'ltr'}];
  const outcome=await p.evaluate(({authored,scale})=>{
    const e=document.querySelector('.ap-summary');
    if(scale!==1)e.style.fontSize=parseFloat(getComputedStyle(e).fontSize)*scale+'px';
    const entries=authored.map(({text},i)=>{if(i)e.append('\n');const s=document.createElement('span');s.textContent=text;e.append(s);return s});
    const measure=s=>{
      const n=s.firstChild,a=new Range(),z=new Range();a.setStart(n,0);a.setEnd(n,1);z.setStart(n,n.length-1);z.setEnd(n,n.length);
      const x=a.getBoundingClientRect(),y=z.getBoundingClientRect(),r=e.getBoundingClientRect(),all=new Range();all.selectNodeContents(s);
      const parts=[...all.getClientRects()];
      return {order:Math.sign(y.left+y.right-x.left-x.right),sameLine:Math.min(x.bottom,y.bottom)>Math.max(x.top,y.top)+.5,top:x.top,
        contained:parts.length>0&&parts.every(q=>q.left>=r.left-.5&&q.right<=r.right+.5&&q.top>=r.top-.5&&q.bottom<=r.bottom+.5),
        region:{left:Math.floor(Math.min(...parts.map(q=>q.left-r.left)))-1,right:Math.ceil(Math.max(...parts.map(q=>q.right-r.left)))+1,
          top:Math.floor(Math.min(...parts.map(q=>q.top-r.top)))-1,bottom:Math.ceil(Math.max(...parts.map(q=>q.bottom-r.top)))+1}};
    };
    const samples=entries.map(measure),c=getComputedStyle(e);
    return {samples,text:e.textContent,clamp:c.webkitLineClamp,overflow:c.overflow,whiteSpace:c.whiteSpace};
  },{authored,scale});
  const summary=p.locator('.ap-summary'),image=()=>summary.screenshot({animations:'disabled',scale:'css'});
  const before=await image();
  // Suppress only the authored ink, leaving the background and layout unchanged.
  await summary.locator('span').evaluateAll(es=>es.forEach(e=>{e.style.setProperty('color','transparent','important');e.style.setProperty('text-shadow','none','important')}));
  const withoutInk=await image();
  await summary.locator('span').evaluateAll(es=>es.forEach(e=>{e.style.removeProperty('color');e.style.removeProperty('text-shadow')}));
  assert.equal(outcome.text,authored.map(l=>l.text).join('\n'));
  assert.equal(outcome.whiteSpace,'pre-wrap');assert.equal(outcome.clamp,'none');assert.equal(outcome.overflow,'visible');
  for(const [i,sample] of outcome.samples.entries()){
    assert.ok(sample.sameLine&&sample.contained,`full paragraph ${i+1} is visible`);
    if(i)assert.ok(sample.top>outcome.samples[i-1].top);
    assert.equal(sample.order,authored[i].dir==='rtl'?-1:1);
  }
  for(const [i,{region}] of outcome.samples.entries()){
    assert.ok(region.right>region.left&&region.bottom>region.top,JSON.stringify(region));
    if(i)assert.ok(region.top>=outcome.samples[i-1].region.bottom,'authored paragraph ink regions must not overlap');
    const delta=await rasterChange(p,withoutInk,before,region);
    assert.ok(delta.sameSize&&!delta.alphaChanged&&delta.insideChanged>3&&delta.insideMaxRGB>32,
      'Full paragraph '+(i+1)+' has visible ink: '+JSON.stringify({region,delta}));
  }
  restoredRaster(await rasterChange(p,before,await image()));
  assert.deepEqual(requests,[]);
});
