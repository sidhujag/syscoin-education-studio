// Inert authored Knowledge header; no application, navigation, reads, or actions.
const {test,before,after}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {chromium,webkit}=require('playwright-core'),portal=path.resolve(__dirname,'../portal'),read=n=>fs.readFileSync(path.join(portal,n),'utf8');
const css=['style','participants','knowledge','portraits','call-media','stage','team-board'].map(f=>read(f+'.css')).join('\n');
const chrome=read('index.html').match(/<div class="kb-top">[\s\S]*?<\/div>/)[0];
const W=process.env.STUDIO_STATIC_WEBKIT==='1';let browser;before(async()=>browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const [width,height,scale] of [[280,340,1],[320,240,2],[374,180,1],[375,180,1],[390,640,1],[1180,760,1]])for(const selected of [true,false])
test('Knowledge header logical groups '+[width,height,scale,selected?'reader':'browse'].join(' '),async t=>{
 const pages=[];t.after(async()=>{for(const p of pages)await p.close()});const found=[];
 for(const dir of ['ltr','rtl']){
  const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:'block',reducedMotion:'reduce'});pages.push(p);const requests=[],errors=[];
  await p.route('**/*',r=>{requests.push(r.request().url());return r.abort()});p.on('pageerror',e=>errors.push(e.message));
  await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><dialog id="knowledge"'+(selected?' class="kb-selected"':'')+' aria-labelledby="knowledge-title">'+(selected?chrome.replace('id="knowledge-back" hidden','id="knowledge-back"'):chrome)+'<div class="kb-body"><div class="kb-browser"><div id="knowledge-results"><p>Fictional overview.</p></div></div><section id="knowledge-detail" tabindex="-1"><h3>Reference</h3><p class="kb-text">Fictional reading.</p></section></div></dialog></html>');
  await p.evaluate(scale=>{const d=document.querySelector('dialog');d.showModal();document.activeElement?.blur();const es=[...d.querySelectorAll('.kb-top,.kb-top *')],sizes=es.map(e=>parseFloat(getComputedStyle(e).fontSize));if(scale!==1)es.forEach((e,i)=>e.style.setProperty('font-size',sizes[i]*scale+'px','important'));},scale);
  const result=await p.evaluate(()=>{const top=document.querySelector('.kb-top'),title=document.querySelector('#knowledge-title'),rtl=getComputedStyle(top).direction==='rtl',box=e=>e.getBoundingClientRect(),a=box(top),b=box(document.querySelector('#knowledge-back')),r=box(document.querySelector('#knowledge-refresh')),c=box(document.querySelector('#knowledge-close'));
   const controls=[...top.querySelectorAll('button')].filter(e=>!e.hidden),shape=controls.map(e=>{const g=box(e);return {id:e.id,w:g.width,h:g.height,inside:g.left>=a.left-.5&&g.right<=a.right+.5&&g.top>=a.top-.5&&g.bottom<=a.bottom+.5,hit:e.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2))};});
   const gap=rtl?r.left-c.right:c.left-r.right,backGap=rtl?b.left-r.right:r.left-b.right;
   return {dir:rtl?'rtl':'ltr',hiddenTitle:getComputedStyle(title).position==='absolute',header:[a.width,a.height],gap,backGap,shape,spill:top.scrollWidth-top.clientWidth};});
  // Native focus order in both directions without activating controls.
  const ids=selected?['knowledge-back','knowledge-refresh','knowledge-close']:['knowledge-refresh','knowledge-close'];
  await p.locator('#'+ids[0]).focus();const keyboard=[];for(let i=0;i<ids.length;i++){if(i)await p.keyboard.press('Tab');keyboard.push(await p.locator('#'+ids[i]).evaluate(e=>{const r=e.getBoundingClientRect(),s=getComputedStyle(e);return e===document.activeElement&&e.matches(':focus-visible')&&s.outlineStyle==='solid'&&e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));}));}
  assert.ok(result.shape.every(c=>c.inside&&c.hit&&c.w>0&&c.h>0)&&keyboard.every(Boolean)&&result.spill<=1,JSON.stringify({result,keyboard}));assert.deepEqual(errors,[]);assert.deepEqual(requests,[]);found.push(result);
 }
 console.log('KNOWLEDGE_HEADER_GROUPS',JSON.stringify({width,height,scale,selected,found}));
 const [ltr,rtl]=found;assert.equal(ltr.shape.length,rtl.shape.length);assert.deepEqual(ltr.header,rtl.header);
 // Native bidi shaping can alter a natural advance by one 1/64px unit.
 // Compare actual control sizes without changing the strict grouping gap.
 for(let i=0;i<ltr.shape.length;i++){
  const {w,h,...a}=ltr.shape[i],{w:rw,h:rh,...b}=rtl.shape[i];assert.deepEqual(a,b);assert.ok(Math.abs(w-rw)<=.05&&Math.abs(h-rh)<=.05,JSON.stringify(found));
 }
 if(selected&&ltr.hiddenTitle&&ltr.backGap>16){assert.ok(ltr.gap<=5&&rtl.gap<=5&&rtl.backGap>16,JSON.stringify(found));}
 else assert.ok(Math.abs(ltr.gap-rtl.gap)<=.5,JSON.stringify(found));
});
