// Source-shaped offline fictional video/audio labels. No media files, decode, open, download or navigation.
const {before,after,test}=require('node:test'),assert=require('node:assert/strict'),path=require('node:path');
const {chromium}=require('playwright-core'), fs=require('fs');
const css=fs.readFileSync(path.resolve(__dirname,'../portal/style.css'),'utf8');
let b;before(async()=>b=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>b?.close());
for(const kind of ['video','audio'])for(const scale of [1,3])for(const dir of ['ltr','rtl'])for(const state of ['retry','opening','loading','healthy'])test('Shared nonphoto media visible retry and pending ink · 320px '+kind+' '+scale+'× '+dir+' '+state,async t=>{
const p=await b.newPage({viewport:{width:320,height:640},offline:true,serviceWorkers:'block',reducedMotion:'reduce'});t.after(()=>p.close());
const requests=[];await p.route('**/*',r=>{requests.push(r.request().url());return r.abort()});
const swatch='data:image/svg+xml,'+encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 8 8"><path fill="#27473e" d="M0 0h8v8H0z"/></svg>');
// media.js renders video as .preview > img + span and audio as
// .preview.audio-file > span, replacing that span with small > status
// while pending. The local decorative swatch is not a real media preview.
const healthyLabel=kind==='audio'?'▶ Audio':'▶';
const tile=(id,label)=>'<article class="shelf-entry"><div class="chat-file"><button id="'+id+'" type="button" class="preview'+(kind==='audio'?' audio-file':'')+'" aria-label="Fictional media reader">'+(kind==='video'?'<img alt="Video preview" src="'+swatch+'">':'')+label+'</button></div><div class="shelf-meta"><button type="button" class="shelf-jump">Jan 9</button><button type="button" class="shelf-save">↓</button></div></article>';
await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><dialog id="detail" class="maximized" data-side="shared"><div class="chat-head"><h2>Fictional chat</h2></div><div id="chat-body"><aside id="chat-side" aria-labelledby="side-title"><div class="side-head"><h3 id="side-title">Shared</h3><button type="button" id="side-close" aria-label="Close shared">×</button></div><div id="side-shared"><div class="thread-shelf"><div class="shelf-tabs" role="tablist" aria-label="Conversation attachments"><button type="button" class="shelf-tab" role="tab" aria-selected="true">Media</button><button type="button" class="shelf-tab" role="tab" aria-selected="false" tabindex="-1">Files</button><button type="button" class="shelf-tab" role="tab" aria-selected="false" tabindex="-1">Links</button></div><div class="shelf-panel" role="tabpanel"><div class="shelf-list" data-category="media">'+tile('other','<span>'+healthyLabel+'</span>')+tile('probe','<span>'+healthyLabel+'</span>')+tile('healthy','<span>'+healthyLabel+'</span>')+'</div></div></div></div></aside><div id="chat-main"><section id="chat"></section></div></div></dialog></html>');
await p.locator('#detail').evaluate(e=>e.showModal());
const paint=()=>p.evaluate(()=>document.fonts.ready.then(()=>new Promise(ok=>requestAnimationFrame(()=>requestAnimationFrame(ok)))));
await paint();
const healthy=()=>p.locator('#healthy').evaluate(e=>[e.getBoundingClientRect().width,e.getBoundingClientRect().height]);
const ordinary=await healthy(),width=await p.locator('#probe').evaluate(e=>e.getBoundingClientRect().width);assert.ok(width>=88&&width<100,'actual three-column narrow gallery width: '+width);assert.ok(Math.abs(ordinary[1]-width)<.05);
await p.evaluate(([state,scale,kind])=>{const b=document.querySelector('#probe'), prior=b.lastElementChild;prior.outerHTML=state==='retry'?'<span class="media-retry">Try again</span>':state==='healthy'?'<span>'+(kind==='audio'?'▶ Audio':'▶')+'</span>':'<small><span role="status"'+(state==='loading'?' class="still-loading"':'')+'>'+ (state==='loading'?'Loading…':'Opening…')+'</span></small>';const span=b.querySelector('span');span.style.fontSize=(kind==='audio'?13:12)*scale+'px';if(state==='opening'||state==='loading')b.setAttribute('aria-disabled','true');else b.removeAttribute('aria-disabled');},[state,scale,kind]);await p.locator('#probe').evaluate(e=>e.scrollIntoView({block:'center',inline:'nearest'}));await paint();
const measure=()=>p.evaluate(()=>{let b=document.querySelector('#probe'),s=b.querySelector('span'),r=b.getBoundingClientRect(),n=s.firstChild;const ranges=[];if(n)for(let i=0;i<n.length;i++){if(/\s/.test(n.data[i]))continue;const q=new Range;q.setStart(n,i);q.setEnd(n,i+1);const x=q.getBoundingClientRect();ranges.push([n.data[i],x.left-r.left,x.top-r.top,x.right-r.right,x.bottom-r.bottom, x.width>0&&x.height>0&&b.contains(document.elementFromPoint(x.x+x.width/2,x.y+x.height/2))]);}return {w:r.width,h:r.height,full:ranges.every(x=>x[1]>=-.5&&x[2]>=-.5&&x[3]<=.5&&x[4]<=.5&&x[5]),range:ranges};});const result=await measure();assert.ok(result.range.length>0&&result.range.every(x=>x[3]-x[1]+result.w>0&&x[4]-x[2]+result.h>0),'positive glyph dimensions');if(state!=='healthy'||kind==='audio'){
const loc=p.locator('#probe span'),button=p.locator('#probe');
const saved=await loc.getAttribute('style'),buttonSaved=await button.getAttribute('style');
const shot=()=>p.screenshot({animations:'disabled',caret:'hide',scale:'css'});
const hide=()=>loc.evaluate(e=>e.style.setProperty('color','transparent','important'));
const restore=()=>loc.evaluate((e,s)=>s===null?e.removeAttribute('style'):e.setAttribute('style',s),saved);
const actual=await shot();await hide();const blank=await shot();await restore();
await button.evaluate(e=>{e.style.setProperty('overflow','visible','important');e.style.setProperty('z-index','1','important')});
const referenceGeometry=await measure();
const shape=m=>({...m,full:undefined,range:m.range.map(r=>r.slice(0,5))});
assert.deepEqual(shape(referenceGeometry),shape(result),'unclipped paint reference keeps exact glyph geometry');
const ref=await shot();await hide();const refBlank=await shot();await restore();await button.evaluate((e,s)=>s===null?e.removeAttribute('style'):e.setAttribute('style',s),buttonSaved);
assert.deepEqual(await measure(),result,'exact clipping and styling restored');
const ink=await p.evaluate(async ([data,gs])=>{
const decode=async a=>{const img=await createImageBitmap(new Blob([new Uint8Array(a)],{type:'image/png'}));const c=new OffscreenCanvas(img.width,img.height),ctx=c.getContext('2d');ctx.drawImage(img,0,0);return{w:c.width,h:c.height,p:ctx.getImageData(0,0,c.width,c.height).data}};
const [a,b,r,q]=await Promise.all(data.map(decode)), d=(u,v,i)=>Math.max(...[0,1,2].map(k=>Math.abs(u.p[i+k]-v.p[i+k])));
const box=document.querySelector('#probe').getBoundingClientRect();
return gs.map(g=>{let expected=0,missing=0;for(let y=Math.max(0,Math.floor(box.y+g[2])-1);y<Math.min(a.h,Math.ceil(box.bottom+g[4])+1);y++)for(let x=Math.max(0,Math.floor(box.x+g[1])-1);x<Math.min(a.w,Math.ceil(box.right+g[3])+1);x++){const i=4*(y*a.w+x);if(d(r,q,i)>16){expected++;if(d(a,b,i)<=2)missing++;}}return{c:g[0],expected,missing}})},[[actual,blank,ref,refBlank].map(x=>[...x]),result.range]);
console.log('NONPHOTO_INK',JSON.stringify({kind,scale,dir,state,result,ink}));assert.ok(result.full&&ink.every(g=>g.expected>0&&g.missing===0),state+' fully visible native glyphs: '+JSON.stringify({w:result.w,h:result.h,ink}));if(scale===1)assert.equal(result.h,width,'ordinary square tile height unchanged');
}else if(scale===1)assert.equal(result.h,width,'ordinary healthy tile remains square');assert.equal(result.w,width);assert.deepEqual(await healthy(),ordinary,'adjacent ordinary tile remains square and unchanged');if(kind==='video')assert.ok(await p.locator('#probe img').evaluate(e=>Math.abs(e.getBoundingClientRect().width-e.getBoundingClientRect().height)<.6),'decorative swatch remains square');

await p.locator('#probe').focus();await p.keyboard.press('Tab');assert.equal(await p.locator('#probe').evaluate(e=>document.activeElement===e),false);await p.keyboard.press('Shift+Tab');assert.equal(await p.locator('#probe').evaluate(e=>document.activeElement===e),true);
assert.deepEqual(requests,[]);console.log('GALLERY_WIDTH',width,'scale',scale,'dir',dir);
});
