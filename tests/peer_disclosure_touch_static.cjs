// Detached generic reading disclosures. No real records, app scripts or activation.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict'),{before,after,test}=require('node:test'),{chromium,webkit}=require('playwright-core');
const css=['style','knowledge'].map(n=>fs.readFileSync(path.join(__dirname,'../portal',n+'.css'),'utf8')).join('\n');
const previous=css.replace('#peer-uses>summary,#peers .learn-item>summary,#report-help>summary','#peer-uses>summary,#report-help>summary');
assert.notEqual(css,previous);
const item=(title,flag=false)=>'<details class="learn-item"><summary'+(flag?' class="peer-flag"':'')+'><strong dir="auto">'+title+'</strong><small>Fictional · note</small></summary><p>Ordinary fictional text.</p></details>';
const markup='<main class="shell"><section id="work-tools"><details class="learn learn-item" id="peers" data-work-tool open><summary>Example records</summary><details class="learn-item" id="peer-uses" open><summary>Example shared records</summary><div id="uses-records">'+item('Example four')+item('Example five')+'</div></details><div id="peer-records">'+item('Example one')+item('Example two',true)+item('Example three')+'</div></details></section></main>';
const W=process.env.STUDIO_STATIC_WEBKIT==='1';let browser;
before(async()=>browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
async function measure(p,stylesheet,height,scale,dir){
 await p.setViewportSize({width:320,height});await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+stylesheet+'</style>'+markup+'</html>');
 await p.evaluate(scale=>{const es=[...document.querySelectorAll(':is(#peer-records,#uses-records) summary,:is(#peer-records,#uses-records) summary *')],sz=es.map(e=>parseFloat(getComputedStyle(e).fontSize));es.forEach((e,i)=>e.style.fontSize=sz[i]*scale+'px')},scale);
 return p.evaluate(()=>{const rows=[];for(const e of document.querySelectorAll(':is(#peer-records,#uses-records) summary')){e.scrollIntoView({block:'center',inline:'nearest'});const r=e.getBoundingClientRect(),points=b=>[[b.x+b.width/2,b.y+b.height/2],[b.x+1,b.y+b.height/2],[b.right-1,b.y+b.height/2],[b.x+b.width/2,b.top+1],[b.x+b.width/2,b.bottom-1]],hit=Array.from({length:5},(_,i)=>{const [,y]=points(e.getBoundingClientRect())[i];scrollBy({top:y-innerHeight/2,behavior:"instant"});const [x,yy]=points(e.getBoundingClientRect())[i];return e.contains(document.elementFromPoint(x,yy))});rows.push({text:e.innerText,w:r.width,h:r.height,hit,min:getComputedStyle(e).minHeight})}return{rows,coarse:matchMedia('(any-pointer:coarse)').matches,overflow:document.documentElement.scrollWidth-innerWidth}});
}
for(const coarse of [false,true])for(const height of [240,480])for(const scale of [.65,1,3])for(const dir of ['ltr','rtl'])
test('Nested reading disclosure touch size '+[coarse,height,scale,dir].join(' '),async t=>{
 const p=await browser.newPage({offline:true,serviceWorkers:'block',hasTouch:coarse,isMobile:false,reducedMotion:'reduce'});t.after(()=>p.close());const requests=[];await p.route('**/*',r=>{requests.push(r.request().url());return r.abort()});
 const base=await measure(p,previous,height,scale,dir),next=await measure(p,css,height,scale,dir);
 assert.equal(next.coarse,coarse);assert.equal(base.coarse,coarse);assert.ok(next.overflow<=1);assert.equal(next.rows.length,5);assert.deepEqual(next.rows.map(r=>r.text),base.rows.map(r=>r.text));
 if(!coarse)assert.deepEqual(next,base,'fine pointer stays unchanged');else{
  assert.ok(next.rows.every(r=>r.w>=44&&r.h>=44&&r.hit.every(Boolean)),JSON.stringify(next));
  if(scale===1||scale===.65)assert.ok(base.rows.some(r=>r.h<44),'baseline proves short target');
  assert.ok(next.rows.every((r,i)=>r.h>=base.rows[i].h&&r.w===base.rows[i].w),'no narrower or shorter target');
 }
 assert.ok(next.rows.every(r=>r.hit.every(Boolean)),JSON.stringify(next));assert.deepEqual(requests,[]);
});
