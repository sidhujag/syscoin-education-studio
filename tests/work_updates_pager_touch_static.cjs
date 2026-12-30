// Literal Work updates pager controls with fictional reading text; no app or actions.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');const {before,after,test}=require('node:test'),{chromium}=require('playwright-core');
const portal=path.resolve(__dirname,'../portal'),css=fs.readFileSync(path.join(portal,'style.css'),'utf8');
const markup=fs.readFileSync(path.join(portal,'index.html'),'utf8').match(/<div class="columns" id="briefing" hidden>[\s\S]*?<\/section>/)[0].replace('id="briefing" hidden','id="briefing"').replace('id="project-back" hidden','id="project-back"').replace('id="show-more" hidden','id="show-more"').replace('<div id="initiatives"></div>','<div id="initiatives"><p>Fictional reading update.</p></div>')+'</div>';
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const width of [320,568,1180])for(const dir of ['ltr','rtl'])for(const coarse of [false,true])test('Work update pager '+width+' '+dir+' coarse='+coarse,async t=>{
 const p=await browser.newPage({viewport:{width,height:480},hasTouch:coarse,offline:true,serviceWorkers:'block'});t.after(()=>p.close());const requests=[];await p.route('**/*',r=>{requests.push(r.request().url());return r.abort()});
 await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><main class="shell"><section id="activity">'+markup+'</section></main></html>');
 assert.equal(await p.locator('#briefing button:visible').count(),2);
 for(const name of ['Previous page','Show more']){const b=p.getByRole('button',{name,exact:true});await p.keyboard.press('Tab');await b.scrollIntoViewIfNeeded();
 const r=await b.evaluate(e=>{const b=e.getBoundingClientRect(),s=getComputedStyle(e),x=b.x+b.width/2,y=b.y+b.height/2,hit=(x,y)=>e.contains(document.elementFromPoint(x,y));return {coarse:matchMedia('(any-pointer:coarse)').matches,w:b.width,h:b.height,min:s.minHeight,focus:e===document.activeElement&&e.matches(':focus-visible'),full:b.left>=0&&b.right<=innerWidth&&b.top>=0&&b.bottom<=innerHeight,hit:[[x,y],[b.left+1,y],[b.right-1,y],[x,b.top+1],[x,b.bottom-1]].every(([a,b])=>hit(a,b)),nominal:[[x-21,y],[x+21,y],[x,y-21],[x,y+21]].every(([a,b])=>hit(a,b))}});
 assert.equal(r.coarse,coarse);assert.ok(r.focus&&r.full&&r.hit,JSON.stringify(r));if(coarse)assert.ok(r.w>=44&&r.h>=44&&r.nominal,JSON.stringify(r));else assert.ok(Math.abs(r.h-41.6)<.5&&['0px','auto'].includes(r.min),JSON.stringify(r));}
 assert.deepEqual(requests,[]);
});
