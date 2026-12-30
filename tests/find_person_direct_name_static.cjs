// Detached read-only Find title geometry; no route activation or external service.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {before,after,test}=require('node:test'),{chromium,webkit}=require('playwright-core');
const portal=path.join(__dirname,'../portal');
const read=n=>fs.readFileSync(path.join(portal,n),'utf8'),source=read('apps.js');
assert.ok(source.includes('result.dataset.returnKey=JSON.stringify([kind,id])')&&source.includes('return contact.length?div("person-result",result,...contact):result'));
const css=['style.css','apps.css'].map(read).join('\n');
const w=process.env.STUDIO_STATIC_WEBKIT==='1';let browser;
before(async()=>browser=await(w?webkit:chromium).launch(w?{}:{executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
const names=['Alexandria Northern Research Coordination Reader North','Alexandria Northern Research Coordination Reader South'];assert.ok(names.every(n=>n.length<=60));
async function fixture(t,width,scale,dir,withMessage,short=false){
 const p=await browser.newPage({viewport:{width,height:640},offline:true,reducedMotion:'reduce',serviceWorkers:'block'}),requests=[];
 await p.route('**/*',r=>{requests.push(r.request().url());return r.abort()});t.after(async()=>{await p.close();assert.deepEqual(requests,[])});
 await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+' .ap-panel{height:100dvh}</style><section class="ap-panel"><div class="ap-top"><button id="before" type="button">Before</button><h2>Find in Studio</h2></div><div></div><div class="ap-scroll"><div class="ap-content"><div class="ap-list"></div></div></div></section></html>');
 await p.evaluate(({names,scale,withMessage})=>{const list=document.querySelector('.ap-list');names.forEach((name,i)=>{const b=document.createElement('button');b.type='button';b.className='ap-btn ap-row';b.id='person'+i;b.dataset.returnKey=JSON.stringify(['person','fiction-'+i]);b.innerHTML='<span class="ap-copy"><span class="ap-kind">Person</span><strong></strong><small>Fictional public reference</small></span><svg class="ap-forward" viewBox="0 0 24 24" aria-hidden="true"><path d="m9 18 6-6-6-6"/></svg>';b.querySelector('strong').textContent=name;
  if(withMessage){const group=document.createElement('div'),message=document.createElement('button');group.className='ap-person-result';message.className='ap-btn ap-link';message.id='message'+i;message.type='button';message.textContent='Message';group.append(b,message);list.append(group);}else list.append(b);});
  const els=[...document.querySelectorAll('.ap-panel,.ap-panel *')].filter(e=>e instanceof HTMLElement),sizes=els.map(e=>parseFloat(getComputedStyle(e).fontSize));if(scale!==1)els.forEach((e,i)=>e.style.setProperty('font-size',sizes[i]*scale+'px','important'));},{names:short?['Fictional Reader','Fictional Analyst']:names,scale,withMessage});
 await p.evaluate(()=>document.fonts.ready.then(()=>new Promise(ok=>requestAnimationFrame(()=>requestAnimationFrame(ok)))));return p;
}
async function glyphs(p){return p.evaluate(()=>{const port=document.querySelector('.ap-scroll'),miss=[],all=[...document.querySelectorAll('.ap-row .ap-copy strong')];let count=0;for(const [i,e]of all.entries()){const n=e.firstChild,r=new Range();for(let j=0;j<n.length;j++){if(!n.data[j].trim())continue;count++;r.setStart(n,j);r.setEnd(n,j+1);let q=r.getBoundingClientRect(),b=port.getBoundingClientRect();port.scrollTop+=q.y+q.height/2-(b.y+port.clientTop+port.clientHeight/2);q=r.getBoundingClientRect();b=port.getBoundingClientRect();const c=e.getBoundingClientRect(),l=b.left+port.clientLeft,t=b.top+port.clientTop,x=q.x+q.width/2,y=q.y+q.height/2;
 if(!(q.width>0&&q.height>0&&q.left>=c.left-.6&&q.right<=c.right+.6&&q.top>=c.top-2&&q.bottom<=c.bottom+2&&q.left>=l-.6&&q.right<=l+port.clientWidth+.6&&q.top>=t-.6&&q.bottom<=t+port.clientHeight+.6&&x>=0&&x<innerWidth&&y>=0&&y<innerHeight&&e.contains(document.elementFromPoint(x,y))))miss.push({row:i,char:n.data[j],index:j});}}
 return{count,miss,clamps:all.map(e=>getComputedStyle(e).webkitLineClamp),port:port.scrollWidth-port.clientWidth,doc:document.documentElement.scrollWidth-innerWidth};});}
const key=async(p,k)=>{await p.keyboard.press(k);return p.evaluate(()=>document.activeElement.id)};
for(const [width,scale] of [[320,1],[320,2],[320,3],[1180,1],[1180,3]])for(const dir of ['ltr','rtl'])test('Find person complete direct/wrapped name '+[width,scale,dir].join(' '),async t=>{
 const evidence=[];for(const withMessage of [false,true]){const p=await fixture(t,width,scale,dir,withMessage),strong=p.locator('.ap-row .ap-copy strong');assert.deepEqual(await strong.allTextContents(),names);
 const a=await strong.nth(0).screenshot({scale:'css',caret:'hide'}),b=await strong.nth(1).screenshot({scale:'css',caret:'hide'});
 await p.locator('#before').focus();assert.equal(await key(p,'Tab'),'person0');assert.ok(await p.locator('#person0').evaluate(e=>e.matches(':focus-visible')));
 if(withMessage)assert.equal(await key(p,'Tab'),'message0');assert.equal(await key(p,'Tab'),'person1');assert.ok(await p.locator('#person1').evaluate(e=>e.matches(':focus-visible')));
 const read=await glyphs(p);evidence.push({withMessage,identical:a.equals(b),read});await p.close();}
 console.log('FIND_PERSON_DIRECT',JSON.stringify({width,scale,dir,evidence}));for(const x of evidence)assert.ok(x.read.count>0&&!x.read.miss.length&&x.read.port<=1&&x.read.doc<=1,JSON.stringify(x));
});
for(const dir of ['ltr','rtl'])test('Ordinary short direct person geometry unchanged '+dir,async t=>{const p=await fixture(t,320,1,dir,false,true),geometry=await p.evaluate(()=>{const rect=e=>{const r=e.getBoundingClientRect();return{w:r.width,h:r.height,x:r.x,y:r.y}};const rows=[...document.querySelectorAll('.ap-row')],titles=rows.map(r=>r.querySelector('strong')),before=rows.map((r,i)=>[rect(r),rect(titles[i])]);titles.forEach(e=>e.style.webkitLineClamp='2');const old=rows.map((r,i)=>[rect(r),rect(titles[i])]);titles.forEach(e=>e.style.removeProperty('-webkit-line-clamp'));return{before,old};});assert.deepEqual(geometry.before,geometry.old);assert.ok(!(await glyphs(p)).miss.length);});
