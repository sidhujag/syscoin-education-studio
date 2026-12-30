const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {before,after,test}=require('node:test'),{chromium,webkit}=require('playwright-core');
const read=n=>fs.readFileSync(path.join(__dirname,'../portal',n),'utf8'),css=read('style.css'),html=read('index.html');
const literal=html.match(/<div id="email-invitations"[^>]*><\/div>/)?.[0];assert.ok(literal?.includes('aria-label="Email invitations"')&&literal.includes('role="region"'));
const explicit=literal.includes('tabindex="0"'),useW=process.env.STUDIO_STATIC_WEBKIT==='1';let browser;
before(async()=>browser=await(useW?webkit:chromium).launch(useW?{}:{executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
async function setup(t,width,scale,mode){
 const p=await browser.newPage({viewport:{width,height:640},offline:true,reducedMotion:'reduce',serviceWorkers:'block'}),requests=[];
 await p.route('**/*',r=>{requests.push(r.request().url());return r.abort()});t.after(async()=>{await p.close();assert.deepEqual(requests,[])});
 const count=mode==='short'?1:20,rows=Array.from({length:count},(_,i)=>'<article><div><strong>Fictional receipt '+(i+1)+'</strong><small>Claimed · Previously reissued</small></div></article>').join('');
 const pending=mode==='mixed'?'<article><div><strong>Fictional pending receipt</strong><small>Invitation sent</small></div><div class="buttons"><button id="pending" type="button">Revoke</button></div></article>':'';
 const region=literal.replace(' hidden','').replace('</div>',pending+rows+'</div>');
 await p.setContent('<!doctype html><html><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><main class="shell"><section class="panel" id="collaboration"><section id="team-invitations"><button id="before" type="button">Before</button>'+region+'<button id="after" type="button">After</button></section></section></main></html>');
 await p.evaluate(scale=>{const e=document.getElementById('email-invitations'),els=[e,...e.querySelectorAll('*')],sizes=els.map(n=>parseFloat(getComputedStyle(n).fontSize));if(scale!==1)els.forEach((n,i)=>n.style.setProperty('font-size',sizes[i]*scale+'px','important'));},scale);
 await p.evaluate(()=>document.fonts.ready.then(()=>new Promise(ok=>requestAnimationFrame(()=>requestAnimationFrame(ok)))));return p;
}
const active=p=>p.evaluate(()=>document.activeElement.id),key=async(p,k)=>{await p.keyboard.press(k);return active(p)};
async function measure(p){return p.locator('#email-invitations').evaluate(e=>{const last=e.lastElementChild.querySelector('small'),n=last.firstChild,r=new Range(),b=e.getBoundingClientRect(),l=b.left+e.clientLeft,t=b.top+e.clientTop,miss=[];let count=0;
 for(let i=0;i<n.length;i++){if(!n.data[i].trim())continue;count++;r.setStart(n,i);r.setEnd(n,i+1);const q=r.getBoundingClientRect(),x=q.x+q.width/2,y=q.y+q.height/2;
 if(!(q.width>0&&q.height>0&&q.left>=l-.6&&q.right<=l+e.clientWidth+.6&&q.top>=t-.6&&q.bottom<=t+e.clientHeight+.6&&x>=0&&x<innerWidth&&y>=0&&y<innerHeight&&last.contains(document.elementFromPoint(x,y))))miss.push(i);}
 const s=getComputedStyle(e);return{focus:document.activeElement.id,visible:e.matches(':focus-visible'),outline:s.outlineStyle,outlineWidth:s.outlineWidth,top:e.scrollTop,max:e.scrollHeight-e.clientHeight,port:e.scrollWidth-e.clientWidth,doc:document.documentElement.scrollWidth-innerWidth,count,miss,outer:scrollY};});}
async function end(p){await p.keyboard.press('End');try{await p.waitForFunction(()=>{const e=document.getElementById('email-invitations');return e.scrollTop>=e.scrollHeight-e.clientHeight-1},null,{timeout:1000});}catch{}return measure(p);}
for(const width of [320,1180])for(const scale of [1,2])for(const mode of ['terminal','mixed'])test('Invitation local native reader '+[width,scale,mode].join(' '),async t=>{
 const p=await setup(t,width,scale,mode),initial=await measure(p);assert.ok(initial.max>100&&initial.top===0&&initial.miss.length===initial.count,JSON.stringify(initial));
 await p.locator('#before').focus();assert.equal(await active(p),'before');const first=await key(p,'Tab'),reached=await end(p),forward=[first],back=[];
 for(let i=0;i<3&&forward.at(-1)!=='after';i++)forward.push(await key(p,'Tab'));
 for(let i=0;i<3&&back.at(-1)!=='before';i++)back.push(await key(p,'Shift+Tab'));
 console.log('INVITATION_NATIVE',JSON.stringify({engine:useW?'W':'C',explicit,width,scale,mode,initial,first,reached,forward,back}));
 assert.equal(forward.at(-1),'after');assert.equal(back.at(-1),'before');
 assert.equal(first,'email-invitations');assert.equal(reached.focus,'email-invitations');assert.ok(reached.visible&&reached.outline!=='none'&&parseFloat(reached.outlineWidth)>0);assert.ok(reached.top>=reached.max-1&&!reached.miss.length&&reached.port<=1&&reached.doc<=1,JSON.stringify(reached));
 assert.deepEqual(forward,mode==='mixed'?['email-invitations','pending','after']:['email-invitations','after']);assert.deepEqual(back,mode==='mixed'?['pending','email-invitations','before']:['email-invitations','before']);
});
for(const scale of [1,2])test('Short named invitation region native reading stop and outline '+scale,async t=>{
 const p=await setup(t,320,scale,'short'),initial=await measure(p);assert.equal(initial.max,0);assert.ok(!initial.miss.length);await p.locator('#before').focus();
 const clip=await p.locator('#email-invitations').evaluate(e=>{const r=e.getBoundingClientRect();return{x:Math.floor(r.left+r.width/4+scrollX),y:Math.floor(r.top-6+scrollY),width:Math.floor(r.width/2),height:14}});
 const idle=await p.screenshot({clip,scale:'css',caret:'hide'}),next=await key(p,'Tab');
 assert.equal(next,'email-invitations');const state=await measure(p);assert.ok(state.visible&&state.outline!=='none'&&parseFloat(state.outlineWidth)>0);
 assert.ok(!(await p.screenshot({clip,scale:'css',caret:'hide'})).equals(idle),'actual focus paint at local top edge');
 assert.equal(await key(p,'Tab'),'after');assert.equal(await key(p,'Shift+Tab'),'email-invitations');assert.equal(await key(p,'Shift+Tab'),'before');assert.ok(idle.equals(await p.screenshot({clip,scale:'css',caret:'hide'})));
});
