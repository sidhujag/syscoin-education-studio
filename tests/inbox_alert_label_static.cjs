// Inert literal Inbox shell, fictional visible status. No app, alert action,
// messages, requests or actual notification state.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {before,after,test}=require('node:test'),{chromium}=require('playwright-core');
const portal=path.resolve(__dirname,'../portal');
const css=['style','participants','knowledge','portraits','call-media','stage','team-board'].map(f=>fs.readFileSync(path.join(portal,f+'.css'),'utf8')).join('\n');
const html=fs.readFileSync(path.join(portal,'index.html'),'utf8');
const dialog=html.match(/<dialog id="chat-inbox"[\s\S]*?<\/dialog>/)[0].replace('id="inbox-stale" role="status" hidden','id="inbox-stale" role="status"');
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(()=>browser?.close());
for(const [width,height] of [[280,180],[320,180],[568,300],[1180,760]])
for(const scale of [1,2,3])for(const dir of ['ltr','rtl'])
test('Inbox alert label · '+width+'x'+height+' text='+scale+' '+dir,async t=>{
  const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:'block',reducedMotion:'reduce'});
  t.after(()=>p.close());const requests=[];await p.route('**/*',r=>{requests.push(r.request().url());return r.abort();});
  await p.setContent('<!doctype html><html lang="en" dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style>'+dialog+'</html>');
  const result=await p.evaluate(scale=>{
    const d=document.querySelector('#chat-inbox');d.showModal();document.activeElement?.blur();
    const es=[...d.querySelectorAll('*')],sizes=es.map(e=>parseFloat(getComputedStyle(e).fontSize));es.forEach((e,i)=>e instanceof HTMLElement&&e.style.setProperty('font-size',sizes[i]*scale+'px','important'));
    d.scrollLeft=0;
    const labels=['#inbox-notify','#inbox-stale'].map(selector=>{
      const e=d.querySelector(selector),n=e.firstChild;let chars=0,visible=0;
      for(let i=0;i<n.length;i++){
        if(/\s/.test(n.data[i]))continue;
        const r=document.createRange();r.setStart(n,i);r.setEnd(n,i+1);let z=r.getBoundingClientRect(),q=d.getBoundingClientRect();d.scrollTop+=z.top+z.height/2-q.top-q.height/2;
        z=r.getBoundingClientRect();q=d.getBoundingClientRect();chars++;
        if(z.width>0&&z.height>0&&z.left>=Math.max(q.left,0)-.5&&z.right<=Math.min(q.right,innerWidth)+.5&&z.top>=Math.max(q.top,0)-.5&&z.bottom<=Math.min(q.bottom,innerHeight)+.5&&e.contains(document.elementFromPoint(z.x+z.width/2,z.y+z.height/2)))visible++;
      }
      return {selector,text:e.textContent.trim(),chars,visible};
    });
    return {labels,overflow:d.scrollWidth-d.clientWidth,doc:document.documentElement.scrollWidth};
  },scale);
  assert.equal(result.labels[0].text,'Enable alerts');assert.equal(result.labels[0].chars,12);
  assert.ok(result.overflow<=1&&result.doc<=width&&result.labels.every(x=>x.chars>0&&x.chars===x.visible),JSON.stringify(result));
  assert.deepEqual(requests,[]);
});
