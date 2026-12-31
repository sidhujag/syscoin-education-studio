// Detached voice status layout only: no call, media, microphone, or app code mounted.
const fs=require('node:fs'),path=require('node:path'),a=require('node:assert/strict');
const {before,after,test}=require('node:test'),{chromium,webkit}=require('playwright-core');
const read=n=>fs.readFileSync(path.join(__dirname,'../portal',n),'utf8'),index=read('index.html'),voice=read('voice.js'),media=read('call-media.js');
const css=['style.css','participants.css','knowledge.css','portraits.css','call-media.css','stage.css','team-board.css'].map(read).join('\n');
const head=index.slice(index.indexOf('<div class="chat-head">'),index.indexOf('<div id="chat-body">'));
const main=index.slice(index.indexOf('<div id="chat-main">'),index.indexOf('</dialog>',index.indexOf('<div id="chat-main">')));
a.ok(main.includes('<small id="call-status" role="status" tabindex="-1"></small>')&&voice.includes('status("Waiting for microphone access…"+limit)')&&voice.includes('status("Connecting to "+c.member.name+"…"+limit)')&&voice.includes('"Reconnecting · Microphone and sound paused."')&&voice.includes(' · About '));
const symbols=Object.fromEntries(['mic','end'].map(name=>[name,media.match(new RegExp('\\b'+name+':"([^"]+)"'))?.[1]]));a.ok(symbols.mic&&symbols.end);
const helper=voice.slice(voice.indexOf("function fitCallStatusReader(label){"),voice.indexOf("// WebRTC carries the caller’s sound"));a.ok(helper.includes("if(label.tabIndex!==next)label.tabIndex=next;")&&voice.includes('status=value=>{text("call-status",value);fitCallStatusReader(label);};')&&voice.includes("statusSize.observe(label);statusSize.observe(bar);"));
let browser;const W=process.env.STUDIO_STATIC_WEBKIT==='1';before(async()=>browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
const person='Morgan Lee, release verification coordinator',limit=' · About 20 min before sign-in expires';
const texts={permission:'Waiting for microphone access…'+limit,connecting:'Connecting to '+person+'…'+limit,reconnecting:'Reconnecting · Microphone and sound paused.'};
for(const [width,height,scale] of [[320,118,1],[320,180,3],[320,640,1]])for(const dir of height===640?['ltr']:['ltr','rtl'])for(const mode of ['permission','reconnecting'])
test(`Voice status local reader ${width} ${height} ${scale} ${dir} ${mode}`,async t=>{
 const p=await browser.newPage({viewport:{width,height},offline:true,reducedMotion:'reduce',serviceWorkers:'block'}),requests=[];await p.route('**/*',r=>{requests.push(r.request().url());return r.abort()});t.after(async()=>{await p.close();a.deepEqual(requests,[])});
 await p.setContent(`<!doctype html><html dir="${dir}"><meta name="viewport" content="width=device-width,initial-scale=1"><style>${css}</style><dialog id="detail" class="maximized" aria-labelledby="person"><aside id="chat-rail" hidden></aside>${head}<div id="chat-body"><aside id="chat-side" hidden></aside>${main}</dialog></html>`);
 await p.evaluate(({scale,mode,text,person,symbols,helper})=>{
   const $=id=>document.getElementById(id),dialog=$('detail');
   $('person').textContent=person;$('sector').textContent='Agent';$('chat-avatar').textContent='ML';$('expand-chat').hidden=false;
   $('call-bar').hidden=false;$('hangup').hidden=false;$('mute').hidden=mode!=='reconnecting';$('call-status').textContent=text;
   $('call-bar').classList.toggle('live',mode==='reconnecting');$('call-bar').classList.toggle('reconnecting',mode==='reconnecting');
   for(const [id,label,symbol] of [['hangup','End call','end'],['mute','Mute','mic']]){
     const b=$(id),svg=document.createElementNS('http://www.w3.org/2000/svg','svg'),path=document.createElementNS(svg.namespaceURI,'path');svg.setAttribute('viewBox','0 0 24 24');svg.setAttribute('aria-hidden','true');path.setAttribute('d',symbols[symbol]);svg.append(path);const caption=document.createElement('span');caption.className='sr';caption.textContent=label;b.dataset.symbol=symbol;b.title=label;b.setAttribute('aria-label',label);b.replaceChildren(svg,caption);
   }
   $('chat').hidden=false;const msg=document.createElement('article');msg.textContent='Fictional message for layout only.';$('messages').append(msg);
   const els=[...document.querySelectorAll('#detail,#detail *')].filter(e=>e instanceof HTMLElement),sizes=els.map(e=>parseFloat(getComputedStyle(e).fontSize));if(scale!==1)els.forEach((e,i)=>e.style.setProperty('font-size',sizes[i]*scale+'px','important'));
   window.nativeActivations=[];document.addEventListener('click',e=>{nativeActivations.push(e.target.id||e.target.tagName);e.preventDefault();},true);document.addEventListener('submit',e=>{nativeActivations.push('submit');e.preventDefault();},true);
   dialog.showModal();
   const fit=Function(helper+';return fitCallStatusReader')();
   const label=$('call-status'),bar=$('call-bar');window.fitStatus=()=>fit(label);
   const size=new ResizeObserver(window.fitStatus);size.observe(label);size.observe(bar);window.fitStatus();
 },{scale,mode,text:texts[mode],person,symbols,helper});
 const status=p.locator('#call-status'),bar=p.locator('#call-bar'),end=p.locator('#hangup'),mute=p.locator('#mute');
 const settle=()=>p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));await settle();
 const sample=()=>status.evaluate(e=>{const q=id=>document.getElementById(id),d=q('detail'),b=q('call-bar'),r=e.getBoundingClientRect(),bounds=x=>{const r=x.getBoundingClientRect();return {top:r.top+x.clientTop,bottom:r.top+x.clientTop+x.clientHeight,left:r.left+x.clientLeft,right:r.left+x.clientLeft+x.clientWidth}};let clip={top:0,left:0,right:innerWidth,bottom:innerHeight};for(let el=e;el;el=el.parentElement){const s=getComputedStyle(el);if(el===e||/(auto|scroll|hidden|clip)/.test(s.overflowY+' '+s.overflowX)){const z=bounds(el);clip={top:Math.max(clip.top,z.top),bottom:Math.min(clip.bottom,z.bottom),left:Math.max(clip.left,z.left),right:Math.min(clip.right,z.right)};}}const n=e.firstChild,glyphs=[];for(const m of n.data.matchAll(/\S/gu)){const range=new Range();range.setStart(n,m.index);range.setEnd(n,m.index+m[0].length);const g=range.getBoundingClientRect();glyphs.push({i:m.index,c:m[0],x:g.x,y:g.y,w:g.width,h:g.height,full:g.width>0&&g.height>0&&g.top>=clip.top-.5&&g.bottom<=clip.bottom+.5&&g.left>=clip.left-.5&&g.right<=clip.right+.5,hit:e.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2))});}const control=id=>{const x=q(id),y=x.getBoundingClientRect();return {hidden:x.hidden,focus:document.activeElement===x,rect:y.toJSON(),hit:x.contains(document.elementFromPoint(y.x+y.width/2,y.y+y.height/2))}};return{rect:r.toJSON(),clip,scroll:e.scrollTop,max:e.scrollHeight-e.clientHeight,client:e.clientHeight,overflowY:getComputedStyle(e).overflowY,tabIndex:e.tabIndex,barScroll:b.scrollTop,barMax:b.scrollHeight-b.clientHeight,outer:d.scrollTop,outerMax:d.scrollHeight-d.clientHeight,active:document.activeElement.id||document.activeElement.tagName,glyphs,hangup:control('hangup'),mute:control('mute'),spill:Math.max(d.scrollWidth-d.clientWidth,b.scrollWidth-b.clientWidth,e.scrollWidth-e.clientWidth)};});
 const initial=await sample(),keyboard=[],nativeKeys=[],keyboardInk=new Set();await p.evaluate(()=>{document.addEventListener('keydown',e=>{if(e.isTrusted)window.nativeCallKeys??=[];if(e.isTrusted)nativeCallKeys.push({key:e.key,id:e.target.id});},true);});
 // Begin on a known visible header button, then use only actual Tab and
 // keyboard scroll commands. Retain all observed ancestor and local offsets.
 await p.locator('#profile-toggle').focus();await p.keyboard.press('Tab');
 const visited=new Set();for(let i=0;i<25;i++){
   const now=await sample();if(visited.has(now.active))break;visited.add(now.active);
   if(now.active!=='draft'){
     await p.keyboard.press('End');await settle();if(now.active==='call-status')await p.waitForTimeout(250);const last=await sample();
     await p.keyboard.press('Home');await settle();if(now.active==='call-status')await p.waitForTimeout(250);const first=await sample();
     const pages=[];
     if(now.active==='call-status'){
       async function renderKey(key){await p.keyboard.press(key);await p.waitForTimeout(220);const current=await sample();a.equal(current.active,'call-status');a.equal(current.barScroll,initial.barScroll);a.equal(current.outer,initial.outer);const visible=current.glyphs.filter(g=>g.full&&g.hit);pages.push({key,scroll:current.scroll,full:visible.map(g=>g.i)});await paint(visible.filter(g=>!keyboardInk.has(g.i)),keyboardInk);return current;}
       // Default native page/arrow increments need not align every line.
       // Sweep from both ends, then a real arrow-shifted page sequence.
       for(const [start,shift,key] of [['Home',null,'PageDown'],['Home',null,'ArrowDown'],['End',null,'ArrowUp'],['Home','ArrowDown','PageDown'],['End','ArrowUp','PageUp']]){
         if(keyboardInk.size===initial.glyphs.length)break;
         let current=await renderKey(start);if(shift)current=await renderKey(shift);
         for(let step=0;step<25;step++){if(keyboardInk.size===initial.glyphs.length)break;const prior=current.scroll;current=await renderKey(key);if(current.scroll===prior)break;}
       }
       await p.keyboard.press('Home');await p.waitForTimeout(250);
     }
     keyboard.push({active:now.active,start:now.scroll,end:last.scroll,home:first.scroll,barEnd:last.barScroll,outerEnd:last.outer,fullAtEnd:last.glyphs.filter(g=>g.full&&g.hit).map(g=>g.i),fullAtHome:first.glyphs.filter(g=>g.full&&g.hit).map(g=>g.i),pages});
   }
   await p.keyboard.press('Tab');await settle();
 }
 nativeKeys.push(...await p.evaluate(()=>window.nativeCallKeys||[]));
 // Native wheel only, never manufacture local scroll offsets. If another
 // outer reader is responsible, its actual geometry is recorded separately.
 const wanted=new Set(initial.glyphs.map(g=>g.i)),ink=new Set(),attempted=new Set(),wheels=[];
 async function wheelTo(g,s){const target=Math.max(0,Math.min(s.max,s.scroll+Math.round(g.y+g.h/2-(s.clip.top+s.clip.bottom)/2))),dy=target-s.scroll,key=JSON.stringify([s.scroll,dy]);if(Math.abs(dy)<1||attempted.has(key)||s.clip.bottom<=s.clip.top||s.clip.right<=s.clip.left)return;attempted.add(key);const point={x:(s.clip.left+s.clip.right)/2,y:(s.clip.top+s.clip.bottom)/2};if(!await status.evaluate((e,p)=>e.contains(document.elementFromPoint(p.x,p.y)),point))return;await status.evaluate(e=>{window.localCallWheel={trusted:false,end:false,prior:e.scrollTop};e.addEventListener('wheel',ev=>{if(ev.isTrusted)localCallWheel.trusted=true;},{once:true,passive:true});e.addEventListener('scrollend',ev=>{if(ev.isTrusted&&ev.target===e&&localCallWheel.trusted&&e.scrollTop!==localCallWheel.prior)localCallWheel.end=true;},{passive:true});});await p.mouse.move(point.x,point.y);await p.mouse.wheel(0,dy);try{await p.waitForFunction(()=>localCallWheel.trusted&&localCallWheel.end,undefined,{timeout:1000});}catch{}const after=await sample(),trace=await p.evaluate(()=>localCallWheel);wheels.push({dy,before:s.scroll,after:after.scroll,...trace});}
 async function paint(visible,collected=ink){if(!visible.length)return;const clip={x:Math.max(0,Math.floor(Math.min(...visible.map(g=>g.x)))),y:Math.max(0,Math.floor(Math.min(...visible.map(g=>g.y))))};clip.width=Math.min(width,Math.ceil(Math.max(...visible.map(g=>g.x+g.w))))-clip.x;clip.height=Math.min(height,Math.ceil(Math.max(...visible.map(g=>g.y+g.h))))-clip.y;if(clip.width<=0||clip.height<=0)return;const shot=()=>p.screenshot({clip,animations:'disabled',caret:'hide',scale:'css'}),before=await shot();await status.evaluate(e=>e.style.setProperty('color','transparent','important'));let blank;try{blank=await shot();}finally{await status.evaluate(e=>e.style.removeProperty('color'));}const actual=await sample();a.deepEqual(actual.glyphs.filter(g=>visible.some(v=>v.i===g.i)),visible);const ids=await p.evaluate(async({images,visible,clip})=>{async function decode(bytes){let im;try{im=await createImageBitmap(new Blob([new Uint8Array(bytes)],{type:'image/png'}));}catch{im=new Image();im.src='data:image/png;base64,'+btoa(bytes.map(b=>String.fromCharCode(b)).join(''));await im.decode();}const c=document.createElement('canvas');c.width=im.naturalWidth||im.width;c.height=im.naturalHeight||im.height;const ctx=c.getContext('2d');ctx.drawImage(im,0,0);im.close?.();return {w:c.width,h:c.height,d:ctx.getImageData(0,0,c.width,c.height).data};}const [x,y]=await Promise.all(images.map(decode));if(x.w!==y.w||x.h!==y.h||x.w<=0||x.h<=0)throw Error('Raster viewport changed');return visible.filter(g=>{for(let j=Math.max(0,Math.floor(g.y-clip.y));j<Math.min(x.h,Math.ceil(g.y+g.h-clip.y));j++)for(let i=Math.max(0,Math.floor(g.x-clip.x));i<Math.min(x.w,Math.ceil(g.x+g.w-clip.x));i++){const k=(j*x.w+i)*4;if(Math.max(...[0,1,2].map(n=>Math.abs(x.d[k+n]-y.d[k+n])))>16)return true;}return false;}).map(g=>g.i);},{images:[[...before],[...blank]],visible,clip});ids.forEach(id=>collected.add(id));}
 for(const id of wanted){if(ink.has(id))continue;let s=await sample(),g=s.glyphs.find(x=>x.i===id);if(!g.full||!g.hit){await wheelTo(g,s);s=await sample();}await paint(s.glyphs.filter(g=>g.full&&g.hit&&!ink.has(g.i)));}
 const final=await sample(),ax=await status.ariaSnapshot();a.ok(initial.glyphs.length>0&&initial.glyphs.every(g=>g.w>0&&g.h>0));a.equal(await status.textContent(),texts[mode]);a.deepEqual(await p.evaluate(()=>nativeActivations),[]);
 const keys=keyboard.filter(k=>k.active==='call-status'),keyGlyphs=new Set(keyboard.flatMap(k=>[...k.fullAtEnd,...k.fullAtHome,...k.pages.flatMap(x=>x.full)]));
 const summarize=({glyphs,...rest})=>({...rest,full:glyphs.filter(g=>g.full&&g.hit).length,total:glyphs.length});
 console.log('CALL_STATUS_READER',JSON.stringify({width,height,scale,dir,mode,initial:summarize(initial),final:summarize(final),keyboard,keys,nativeKeys,keyGlyphs:keyGlyphs.size,keyboardInk:keyboardInk.size,ink:ink.size,total:wanted.size,wheels,ax,activation:[]}));
 a.equal(ink.size,wanted.size,'All actual status text remains positively painted through trusted reader wheel');
 const scrollable=initial.client>0&&initial.max>0&&['auto','scroll'].includes(initial.overflowY);
 a.equal(initial.tabIndex,scrollable?0:-1);
 if(scrollable){a.equal(keys.length,1);a.ok(keys[0].end>=initial.max-1&&keys[0].home<=1&&keys[0].barEnd===initial.barScroll&&keys[0].outerEnd===initial.outer,JSON.stringify(keys));a.equal(keyboardInk.size,wanted.size,"All status glyphs must be reachable by actual native keyboard scroll");}
 else a.equal(keys.length,0);
 // On an ordinary resized viewport the same live text need not be a new
 // keyboard stop; the current reader keeps existing focus until actual Tab.
 const chosen=await end.evaluate(e=>{e.focus();return e===document.activeElement;});a.ok(chosen);
 if(initial.max>0){await p.setViewportSize({width:1180,height:720});await p.waitForFunction(()=>document.querySelector('#call-status').tabIndex===-1);a.ok(await end.evaluate(e=>e===document.activeElement));}
 // Terminal feedback remains a programmatic status, not another tab stop.
 await p.evaluate(()=>{const b=document.querySelector('#call-bar'),s=document.querySelector('#call-status');b.classList.remove('live','reconnecting');document.querySelector('#hangup').hidden=document.querySelector('#mute').hidden=true;s.textContent='Call ended.';window.fitStatus();});
 await p.waitForFunction(()=>document.querySelector('#call-status').tabIndex===-1);
 a.equal(await status.getAttribute('role'),'status');a.ok(await status.evaluate(e=>{e.focus();return e===document.activeElement;}));a.deepEqual(await p.evaluate(()=>nativeActivations),[]);
});
