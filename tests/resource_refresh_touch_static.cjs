// Detached ordinary Refresh target; no data, network, activation or app code.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict'),{before,after,test}=require('node:test'),{chromium,webkit}=require('playwright-core');
const css=fs.readFileSync(path.join(__dirname,'../portal/style.css'),'utf8'),previous=css.replace('#copy-calendar-tag,#resource-refresh{min-width:44px;min-height:44px}','#copy-calendar-tag{min-width:44px;min-height:44px}');assert.notEqual(css,previous);
const markup='<main class="shell"><section class="panel" id="access-resources"><details class="settings-disclosure" id="resources" open><summary>Example heading <span class="pill">Optional</span></summary><p>Ordinary fictional reading note.</p><div class="row"><span id="resource-status" role="status">Fictional note</span><button id="resource-refresh" type="button">Refresh</button></div><div class="columns" id="resource-body" hidden></div></details></section></main>';
const W=process.env.STUDIO_STATIC_WEBKIT==='1';let browser;
before(async()=>browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
async function measure(p,theme,width,scale,dir){
 await p.setViewportSize({width,height:300});await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+theme+'</style>'+markup+'</html>');
 await p.evaluate(scale=>{for(const el of document.querySelectorAll('#resource-refresh,#resource-status'))el.style.fontSize=parseFloat(getComputedStyle(el).fontSize)*scale+'px'},scale);
 return p.evaluate(()=>{const e=document.querySelector('#resource-refresh'),s=document.querySelector('#resource-status');e.scrollIntoView({block:'center',inline:'nearest'});const r=e.getBoundingClientRect(),sr=s.getBoundingClientRect(),points=[[r.x+r.width/2,r.y+r.height/2],[r.x+1,r.y+r.height/2],[r.right-1,r.y+r.height/2],[r.x+r.width/2,r.top+1],[r.x+r.width/2,r.bottom-1]],hit=points.map(([x,y])=>e.contains(document.elementFromPoint(x,y)));return {w:r.width,h:r.height,hit,overlap:Math.max(0,Math.min(r.right,sr.right)-Math.max(r.left,sr.left))*Math.max(0,Math.min(r.bottom,sr.bottom)-Math.max(r.top,sr.top)),scroll:document.documentElement.scrollWidth-innerWidth,coarse:matchMedia('(any-pointer:coarse)').matches,caption:e.textContent,status:s.textContent}});
}
for(const touch of [false,true])for(const width of [320,568,1180])for(const scale of [.65,1,3])for(const dir of ['ltr','rtl'])
test('Static Refresh touch target '+[touch,width,scale,dir].join(' '),async t=>{
 const p=await browser.newPage({offline:true,serviceWorkers:'block',hasTouch:touch,isMobile:false,reducedMotion:'reduce'});t.after(()=>p.close());const requests=[];await p.route('**/*',r=>{requests.push(r.request().url());return r.abort()});
 const base=await measure(p,previous,width,scale,dir),next=await measure(p,css,width,scale,dir);
 assert.equal(next.coarse,touch);assert.equal(base.coarse,touch);assert.equal(next.caption,base.caption);assert.equal(next.status,base.status);
 assert.ok(next.overlap===0&&next.scroll<=1&&next.hit.every(Boolean),JSON.stringify(next));
 if(!touch)assert.deepEqual(next,base,'fine-pointer layout unchanged');else{
  assert.ok(next.w>=44&&next.h>=44,JSON.stringify(next));
  if(scale<=1)assert.ok(base.h<44,'baseline short target reproduced');
  assert.ok(next.h>=base.h&&next.w>=base.w,'target never shrinks');
 }
 assert.deepEqual(requests,[]);
});
