// Literal public root disclosures and peer pagers; fictional inert controls only.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict'),{before,after,test}=require('node:test'),{chromium}=require('playwright-core');
const portal=path.resolve(__dirname,'../portal'),css=fs.readFileSync(path.join(portal,'style.css'),'utf8');
const html=fs.readFileSync(path.join(portal,'index.html'),'utf8');
const inbox=html.match(/<dialog id="chat-inbox"[\s\S]*?<\/dialog>/)[0];
const peer=html.match(/<details class="learn learn-item" id="peers"[\s\S]*?<p id="peer-counts"><\/p>/)[0].replace('data-work-tool hidden','data-work-tool open').replace('id="peer-newer" type="button" hidden','id="peer-newer" type="button"').replace('id="peer-older" type="button" hidden','id="peer-older" type="button"')+'</details>';
const owner=html.match(/<details class="trace" id="owner-wait" hidden><\/details>/)[0].replace(' hidden></details>','><summary>Owner decisions · None waiting</summary></details>');
const controls={inbox:['#organize>summary'],peer:['#peer-newer','#peer-older','#peer-refresh'],owner:['#owner-wait>summary']};
let b;before(async()=>b=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>b?.close());
for(const kind of Object.keys(controls))for(const width of [320,1180])for(const dir of ['ltr','rtl'])for(const coarse of [false,true])for(const scale of [1,2])test([kind,width,dir,coarse,scale].join(' '),async t=>{
const p=await b.newPage({viewport:{width,height:480},hasTouch:coarse,offline:true,serviceWorkers:'block'});t.after(()=>p.close());const req=[];await p.route('**/*',r=>{req.push(r.request().url());return r.abort()});const markup=kind==='inbox'?inbox:kind==='peer'?'<main class="shell"><section id="activity"><div id="work-tools">'+peer+'</div></section></main>':'<main class="shell"><section id="activity"><div class="columns" id="briefing"><section class="panel">'+owner+'</section></div></section></main>';
await p.setContent('<html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style>'+markup+'</html>');
if(kind==='inbox')await p.evaluate(()=>{document.querySelector('dialog').showModal();document.activeElement?.blur()});
await p.evaluate(scale=>{const es=[...document.querySelectorAll('*')].filter(e=>e instanceof HTMLElement),sizes=es.map(e=>parseFloat(getComputedStyle(e).fontSize));es.forEach((e,i)=>e.style.setProperty('font-size',sizes[i]*scale+'px','important'));},scale);
for(let selector of controls[kind]){const l=p.locator(selector);assert.equal(await l.count(),1);await l.focus();await l.scrollIntoViewIfNeeded();
const r=await l.evaluate(e=>{const b=e.getBoundingClientRect(),x=b.x+b.width/2,y=b.y+b.height/2,s=getComputedStyle(e),hit=(x,y)=>e.contains(document.elementFromPoint(x,y));return {h:b.height,w:b.width,focus:e===document.activeElement,coarse:matchMedia('(any-pointer:coarse)').matches,full:b.top>=-.6&&b.left>=-.6&&b.bottom<=innerHeight+.6&&b.right<=innerWidth+.6,nominal:[[-21,0],[21,0],[0,-21],[0,21]].every(([dx,dy])=>hit(x+dx,y+dy)),hit:hit(x,y),display:s.display,min:s.minHeight};});
assert.equal(r.coarse,coarse);assert.ok(r.focus&&r.full&&r.hit,JSON.stringify(r));if(kind!=='peer')assert.equal(r.display,'list-item');
if(coarse)assert.ok(r.h>=44&&r.w>=44&&r.nominal,JSON.stringify({selector,r}));else assert.ok(['0px','auto'].includes(r.min),JSON.stringify({selector,r}));}
assert.deepEqual(req,[]);
});
