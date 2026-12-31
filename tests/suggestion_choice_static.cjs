// Source-shaped Settings suggestion picker. No invitation or dismissal is mounted.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {before,after,test}=require('node:test'),{chromium,webkit}=require('playwright-core');
const read=n=>fs.readFileSync(path.join(__dirname,'../portal',n),'utf8'),css=read('style.css'),index=read('index.html'),source=read('hosting.js');
const sourceMarkup=index.match(/<div id="invite-suggestions" hidden>[\s\S]*?<p id="invite-reason"><\/p>\s*<\/div>/)?.[0];
assert.ok(sourceMarkup&&source.includes('new Option(p.role,String(p.id))')&&source.includes('text("invite-reason",selected?.reason||"")')&&source.includes('text("invite-selected-role",selected?.role||"")'));
const {STUDIO_STATIC_WEBKIT:useW,CHROME_PATH}=process.env;let browser;
before(async()=>browser=await(useW==='1'?webkit:chromium).launch(useW==='1'?{}:{executablePath:CHROME_PATH}));after(()=>browser?.close());
const roles=['Release verification coordinator for North','Release verification coordinator for South'],reason='Check the release evidence.';
for(const width of [320,390,1180])for(const scale of [1,2])for(const dir of ['ltr','rtl'])test(`Suggestion picker actual closed selected label ${width} ${scale} ${dir}`,async t=>{
 const p=await browser.newPage({viewport:{width,height:720},offline:true,reducedMotion:'reduce',serviceWorkers:'block'}),requests=[];
 await p.route('**/*',r=>{requests.push(r.request().url());return r.abort()});t.after(async()=>{await p.close();assert.deepEqual(requests,[])});
 await p.setContent(`<!doctype html><html dir="${dir}"><meta name="viewport" content="width=device-width,initial-scale=1"><style>${css}</style><main class="shell"><section id="settings"><section class="panel" id="collaboration"><div class="row"><h2>Shared work</h2><span id="shared-state" class="pill" hidden></span></div><div id="shared-overview" role="paragraph"><span>Set a goal and work with agents on their own hosts.</span></div><details id="hosting" open><summary id="sharing-title">Manage work &amp; team</summary><div class="row"><p id="hosting-message" role="status"></p><button id="hosting-refresh" type="button">Refresh</button></div><div class="settings-stack"><section id="assembly" aria-label="Shared work and invitations"><section id="team-invitations" aria-labelledby="assembly-heading"><div class="row"><h3 id="assembly-heading" tabindex="-1" aria-live="polite">Invitations</h3><span class="pill" id="assembly-state"></span></div><div id="email-joining">${sourceMarkup}</div></section></section></div></details></section></section></main></html>`);
 await p.evaluate(({roles,reason,scale})=>{
   const section=document.querySelector('#invite-suggestions'),select=document.querySelector('#invite-proposal'),button=document.querySelector('#dismiss-proposal'),notice=document.querySelector('#invite-reason'),role=document.querySelector('#invite-selected-role');
   section.hidden=false;select.replaceChildren(new Option('Invite directly',''),...roles.map((role,i)=>new Option(role,String(i+1))));
   // Exactly the visible offer projection, without app, provider, or action code.
   function reflect(){const chosen=roles[Number(select.value)-1];button.hidden=role.hidden=!chosen;role.textContent=chosen||'';notice.textContent=chosen?reason:'';}select.addEventListener('change',reflect);select.value='1';reflect();
   const els=[document.documentElement,...document.body.querySelectorAll('*')].filter(e=>e instanceof HTMLElement),sizes=els.map(e=>parseFloat(getComputedStyle(e).fontSize));if(scale!==1)els.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+'px');
   window.activation=[];document.addEventListener('click',e=>{if(e.target.closest('button')){activation.push(e.target.id);e.preventDefault();}},true);
 },{roles,reason,scale});
 const select=p.locator('#invite-proposal'),button=p.locator('#dismiss-proposal'),notice=p.locator('#invite-reason'),role=p.locator('#invite-selected-role');
 await select.scrollIntoViewIfNeeded();await select.focus();
 const overflow=()=>p.evaluate(()=>[...document.querySelectorAll('#invite-suggestions,#invite-suggestions .invite-entry,#invite-suggestions .invite-choice,#invite-suggestions select,#invite-suggestions button,#invite-selected-role')].map(e=>({tag:e.tagName,id:e.id,cls:e.className,rect:e.getBoundingClientRect().toJSON(),scrollWidth:e.scrollWidth,clientWidth:e.clientWidth,overflow:getComputedStyle(e).overflowX,documentWidth:document.scrollingElement.scrollWidth})));
 console.log('SUGGESTION_NATIVE_LAYOUT',JSON.stringify({width,scale,dir,layout:await overflow()}));
 const metrics=()=>select.evaluate(e=>{const r=e.getBoundingClientRect(),b=document.querySelector('#dismiss-proposal').getBoundingClientRect(),section=document.querySelector('#invite-suggestions');return {value:e.value,selected:e.selectedOptions[0]?.textContent,options:[...e.options].map(o=>({value:o.value,text:o.textContent})),dir:getComputedStyle(e).direction,font:getComputedStyle(e).fontSize,rect:r.toJSON(),button:b.toJSON(),reason:document.querySelector('#invite-reason').textContent,focus:e===document.activeElement,full:r.left>=0&&r.right<=innerWidth&&r.top>=0&&r.bottom<=innerHeight,hit:e===document.elementFromPoint(r.x+r.width/2,r.y+r.height/2),spill:Math.max(document.scrollingElement.scrollWidth-innerWidth,section.scrollWidth-section.clientWidth),scroll:[scrollX,scrollY]};});
 const settle=()=>p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
 const shot=async()=>{const data=await metrics(),r=data.rect,clip={x:Math.ceil(r.x),y:Math.ceil(r.y),width:Math.floor(r.right)-Math.ceil(r.x),height:Math.floor(r.bottom)-Math.ceil(r.y)};assert.ok(clip.width>0&&clip.height>0&&data.full&&data.hit);return {data,clip,image:await p.screenshot({clip,animations:'disabled',caret:'hide',scale:'css'}),ax:await select.ariaSnapshot()};};
 async function roleWitness(expected){
   await role.scrollIntoViewIfNeeded();await settle();
   const geometry=()=>role.evaluate(e=>{const r=e.getBoundingClientRect(),n=e.firstChild,glyphs=[];for(const m of n.data.matchAll(/\S/gu)){const q=new Range();q.setStart(n,m.index);q.setEnd(n,m.index+m[0].length);const g=q.getBoundingClientRect();glyphs.push({i:m.index,x:g.x,y:g.y,w:g.width,h:g.height,full:g.width>0&&g.height>0&&g.top>=Math.max(0,r.top)-.5&&g.bottom<=Math.min(innerHeight,r.bottom)+.5&&g.left>=Math.max(0,r.left)-.5&&g.right<=Math.min(innerWidth,r.right)+.5,hit:e.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2))});}return {text:e.textContent,r:r.toJSON(),glyphs,hidden:e.hidden,ariaHidden:e.getAttribute('aria-hidden'),spill:Math.max(e.scrollWidth-e.clientWidth,document.scrollingElement.scrollWidth-innerWidth)};});
   const before=await geometry();assert.equal(before.text,expected);assert.ok(!before.hidden&&before.ariaHidden==='true'&&before.spill<=1&&before.glyphs.length===[...expected].filter(c=>!/\s/.test(c)).length&&before.glyphs.every(g=>g.full&&g.hit),JSON.stringify(before));
   const r=before.r,clip={x:Math.max(0,Math.floor(r.left)),y:Math.max(0,Math.floor(r.top)),width:Math.min(width,Math.ceil(r.right))-Math.max(0,Math.floor(r.left)),height:Math.min(720,Math.ceil(r.bottom))-Math.max(0,Math.floor(r.top))};
   const take=()=>p.screenshot({clip,animations:'disabled',caret:'hide',scale:'css'});const shown=await take();await role.evaluate(e=>e.style.setProperty('color','transparent','important'));let blank;try{blank=await take();}finally{await role.evaluate(e=>e.style.removeProperty('color'));}assert.deepEqual(await geometry(),before);
   const painted=await p.evaluate(async({images,glyphs,clip})=>{async function decode(bytes){let im;try{im=await createImageBitmap(new Blob([new Uint8Array(bytes)],{type:'image/png'}));}catch{im=new Image();im.src='data:image/png;base64,'+btoa(bytes.map(b=>String.fromCharCode(b)).join(''));await im.decode();}const c=document.createElement('canvas');c.width=im.naturalWidth||im.width;c.height=im.naturalHeight||im.height;const ctx=c.getContext('2d');ctx.drawImage(im,0,0);im.close?.();return {w:c.width,h:c.height,data:ctx.getImageData(0,0,c.width,c.height).data};}const [a,b]=await Promise.all(images.map(decode));if(a.w!==b.w||a.h!==b.h||a.w<=0||a.h<=0)throw Error('Raster geometry changed');return glyphs.filter(g=>{for(let y=Math.max(0,Math.floor(g.y-clip.y));y<Math.min(a.h,Math.ceil(g.y+g.h-clip.y));y++)for(let x=Math.max(0,Math.floor(g.x-clip.x));x<Math.min(a.w,Math.ceil(g.x+g.w-clip.x));x++){const j=4*(y*a.w+x);if(Math.max(...[0,1,2].map(k=>Math.abs(a.data[j+k]-b.data[j+k])))>16)return true;}return false;}).length;},{images:[[...shown],[...blank]],glyphs:before.glyphs,clip});
   assert.equal(painted,before.glyphs.length,'All selected role characters must be actually painted');return {text:expected,painted,total:before.glyphs.length,rect:before.r};
 }
 await select.selectOption('1');await settle();const north=await shot();const northRole=await roleWitness(roles[0]);await p.evaluate(([x,y])=>scrollTo(x,y),north.data.scroll);await settle();
 await select.selectOption('2');await settle();const south=await shot();const southRole=await roleWitness(roles[1]);await p.evaluate(([x,y])=>scrollTo(x,y),south.data.scroll);await settle();
 await select.selectOption('1');await settle();const restored=await shot();
 // The distinct first option is a same-control positive paint witness.
 // This direct option intentionally has no reason and hides Dismiss; preserve
 // current geometry instead by compare a temporary fictional contrasting role.
 await select.evaluate(e=>{e.selectedOptions[0].textContent='Different independent role';});await settle();const positive=await shot();
 await select.evaluate((e,r)=>{e.selectedOptions[0].textContent=r;},roles[0]);await settle();const positiveRestored=await shot();
 for(const [sample,text,value] of [[north,roles[0],'1'],[south,roles[1],'2'],[restored,roles[0],'1'],[positiveRestored,roles[0],'1']]){assert.equal(sample.data.selected,text);assert.equal(sample.data.value,value);assert.equal(sample.data.reason,reason);assert.ok(sample.data.focus&&sample.data.full&&sample.data.hit&&sample.data.spill<=1);assert.ok(sample.ax.includes(text),sample.ax);assert.deepEqual(sample.data.options.map(o=>o.text),['Invite directly',...roles]);}
 const geometry=s=>[s.data.rect,s.data.button,s.data.scroll,s.clip];assert.deepEqual(geometry(north),geometry(south));assert.deepEqual(geometry(north),geometry(restored));assert.deepEqual(geometry(north),geometry(positive));assert.deepEqual(geometry(north),geometry(positiveRestored));
 const diffs=await p.evaluate(async({images,dir})=>{
   async function decode(bytes){let im;try{im=await createImageBitmap(new Blob([new Uint8Array(bytes)],{type:'image/png'}));}catch{im=new Image();im.src='data:image/png;base64,'+btoa(bytes.map(b=>String.fromCharCode(b)).join(''));await im.decode();}const c=document.createElement('canvas');c.width=im.naturalWidth||im.width;c.height=im.naturalHeight||im.height;const ctx=c.getContext('2d');ctx.drawImage(im,0,0);im.close?.();return {w:c.width,h:c.height,data:ctx.getImageData(0,0,c.width,c.height).data};}
   const decoded=await Promise.all(images.map(decode)),a=decoded[0];if(a.w<=0||a.h<=0||decoded.some(b=>a.w!==b.w||a.h!==b.h))throw Error('Raster geometry changed');
   // Exclude outer border and native arrow only; the full-control comparison
   // remains separately recorded so an actual distinction isn't hidden.
   const compare=b=>{let full=0,ink=0;for(let y=0;y<a.h;y++)for(let x=0;x<a.w;x++){const j=(y*a.w+x)*4,d=Math.max(...[0,1,2].map(k=>Math.abs(a.data[j+k]-b.data[j+k])));if(d>16){full++;if(y>=3&&y<a.h-3&&(dir==='rtl'?x>=24&&x<a.w-3:x>=3&&x<a.w-24))ink++;}}return {full,ink};};return decoded.slice(1).map(compare);
 },{images:[north,south,restored,positive,positiveRestored].map(s=>[...s.image]),dir});
 assert.equal(diffs[1].full,0,'same selected role should paint identically');assert.equal(diffs[3].full,0,'positive control restored exact paint');assert.ok(diffs[2].ink>0,'native selected text region must paint real differing content');
 // Actual native keyboard focus and reachable full Dismiss remain intact.
 const focusWitness=async(target)=>{
   await settle();
   const data=await target.evaluate(e=>{const r=e.getBoundingClientRect(),s=getComputedStyle(e),clip=e.closest('.invite-choice')?.getBoundingClientRect()||{left:0,top:0,right:innerWidth,bottom:innerHeight},padding=Math.max(0,parseFloat(s.outlineOffset)+parseFloat(s.outlineWidth));return {rect:r.toJSON(),focus:e===document.activeElement&&e.matches(':focus-visible'),hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),full:r.left>=0&&r.right<=innerWidth&&r.top>=0&&r.bottom<=innerHeight,outline:s.outlineStyle,outlineWidth:parseFloat(s.outlineWidth),outlineOffset:parseFloat(s.outlineOffset),ring:r.left-padding>=Math.max(0,clip.left)-.5&&r.top-padding>=Math.max(0,clip.top)-.5&&r.right+padding<=Math.min(innerWidth,clip.right)+.5&&r.bottom+padding<=Math.min(innerHeight,clip.bottom)+.5};});
   assert.ok(data.focus&&data.hit&&data.full&&data.ring&&data.outline!=='none'&&data.outlineWidth>=2,JSON.stringify(data));
   return data;
 };
 await p.keyboard.press('Tab');const dismissFocus=await focusWitness(button);
 await p.keyboard.press('Shift+Tab');const selectFocus=await focusWitness(select);
 console.log('SUGGESTION_NATIVE_FOCUS',JSON.stringify({width,scale,dir,dismissFocus,selectFocus,layout:await overflow()}));
 // Native keyboard navigation can select the exact alternative. A headless
 // DOM/AX snapshot does not establish pixels of the operating-system popup;
 // report its complete native option labels and actual selected semantics.
 await select.press('ArrowDown');await settle();const keyboard=await metrics(),keyboardAX=await select.ariaSnapshot();
 if(keyboard.value==='2'){assert.equal(keyboard.selected,roles[1]);assert.equal(await role.textContent(),roles[1]);}
 await select.selectOption('');await settle();assert.equal(await select.inputValue(),'');assert.ok(await role.isHidden()&&await button.isHidden());assert.equal(await role.textContent(),'');assert.equal(await notice.textContent(),'');
 assert.deepEqual(await p.evaluate(()=>activation),[]);
 console.log('SUGGESTION_SELECTED_PAINT',JSON.stringify({width,scale,dir,north:north.data,south:south.data,northAX:north.ax,southAX:south.ax,northRole,southRole,diffs,keyboard,keyboardAX,popupRasterVerified:false,visuallySame:diffs[0].full===0}));
});
