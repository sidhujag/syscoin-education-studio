const fs=require('node:fs'),path=require('node:path'),a=require('node:assert/strict'),{chromium,webkit}=require('playwright-core'),{before,after,test}=require('node:test');
const r=n=>fs.readFileSync(path.join(__dirname,'../portal',n),'utf8'),source=r('index.html'),markup=source.match(/<dialog id="detail"[^>]*>[\s\S]*?<\/dialog>/)?.[0].replace(/\s(?:src|poster)="[^"]*"/g,''),css=[...source.matchAll(/href="\/([^"/]+\.css)"/g)].map(m=>r(m[1])).join('\n'),fix='#member-inspection>.row{flex-wrap:wrap}\n#inspection-status{flex:1 1 min-content;max-width:max-content;overflow-wrap:break-word}',old=css.replace(fix,'');a.notEqual(css,old);
a.ok(markup.includes('id="inspection-status"'));a.ok(r('oversight.js').includes('Couldn’t verify this profile. Refresh to retry.'));
let b;before(async()=>b=await (process.env.STUDIO_STATIC_WEBKIT?webkit.launch():chromium.launch({executablePath:process.env.CHROME_PATH})));after(()=>b?.close());
for(const [width,height,scale] of [[568,280,3],[568,300,3],[320,180,3],[320,640,2],[320,640,3],[1180,640,1]])for(const dir of ['ltr','rtl'])test(`Profile inspection recovery words ${width}×${height} ${scale}× ${dir}`,async t=>{
 const p=await b.newPage({viewport:{width,height},offline:true,serviceWorkers:'block',reducedMotion:'reduce'});t.after(()=>p.close());const requests=[];await p.route('**/*',r=>{requests.push(r.request().url());return r.abort()});let out=[];
 for(const [fixed,theme] of [[false,old],[true,css]]){
  await p.setContent(`<!doctype html><html dir="${dir}"><meta name="viewport" content="width=device-width,initial-scale=1"><style>${theme}</style>${markup}</html>`);
  await p.evaluate(scale=>{const $=id=>document.getElementById(id),d=$('detail');d.classList.add('maximized');d.dataset.side='profile';$('person').textContent='Fictional Reader';$('sector').textContent='Independent teammate';$('profile-toggle').setAttribute('aria-expanded','true');$('profile-name').textContent='Fictional Reader';$('description').textContent='Fictional profile';$('profile-work').hidden=false;$('profile-work').textContent='View tasks';$('group-status').hidden=true;for(const id of ['chat-side','person-more','member-inspection','chat'])$(id).hidden=false;$('member-inspection').open=true;$('inspection-status').textContent='Couldn’t verify this profile. Refresh to retry.';$('inspection-refresh').disabled=false;$('draft').value='Fictional unrelated draft';d.showModal();const els=[d,...d.querySelectorAll('*')].filter(e=>e instanceof HTMLElement),sizes=els.map(e=>parseFloat(getComputedStyle(e).fontSize));if(scale!==1)els.forEach((e,i)=>e.style.setProperty('font-size',sizes[i]*scale+'px','important'));window.activations=[];document.addEventListener('click',e=>{activations.push('click');e.preventDefault()},true)},scale);
  const summary=p.locator('#member-inspection>summary'),refresh=p.locator('#inspection-refresh');await summary.focus();await p.keyboard.press('Tab');
  a.ok(await refresh.evaluate(e=>e===document.activeElement&&e.matches(':focus-visible')));
  const port=p.locator('#person-more'),wheel=await port.evaluate(e=>{const r=e.getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2,start:e.scrollTop,max:e.scrollHeight-e.clientHeight}});
  if(scale===3&&wheel.start>0){
    const delta=-Math.min(100,wheel.start);
    await p.mouse.move(wheel.x,wheel.y);await p.mouse.wheel(0,delta);
    await p.waitForFunction(({start,delta})=>Math.abs(document.querySelector('#person-more').scrollTop-(start+delta))<=1,{start:wheel.start,delta});
  }
  const result=await p.evaluate(()=>{const status=document.querySelector('#inspection-status'),button=document.querySelector('#inspection-refresh'),port=document.querySelector('#person-more'),dialog=document.querySelector('#detail'),rect=e=>e.getBoundingClientRect().toJSON(),initial={status:rect(status),button:rect(button),port:rect(port),dialog:rect(dialog)},focus=document.activeElement===button,visible=button.matches(':focus-visible'),stats=[];
   const aperture=()=>{const p=port.getBoundingClientRect(),d=dialog.getBoundingClientRect();return{top:Math.max(0,p.top+port.clientTop,d.top+dialog.clientTop),bottom:Math.min(innerHeight,p.top+port.clientTop+port.clientHeight,d.bottom-dialog.clientTop),left:Math.max(0,p.left+port.clientLeft,d.left+dialog.clientLeft),right:Math.min(innerWidth,p.left+port.clientLeft+port.clientWidth,d.right-dialog.clientLeft)}};
   for(const e of [status,button]){const n=e.firstChild,words=[],glyphs=[];for(const m of n.data.matchAll(/\S+/gu)){const lines=new Set();for(const [i,c] of [...m[0]].entries()){const q=new Range;q.setStart(n,m.index+i);q.setEnd(n,m.index+i+1);let g=q.getBoundingClientRect(),a=aperture();if(g.top<a.top||g.bottom>a.bottom){port.scrollBy(0,g.top+g.height/2-(a.top+a.bottom)/2);g=q.getBoundingClientRect();a=aperture()}const hit=document.elementFromPoint(g.x+g.width/2,g.y+g.height/2);const line=Math.round(g.y-e.getBoundingClientRect().top);lines.add(line);glyphs.push({c,w:g.width,h:g.height,full:g.width>0&&g.height>0&&g.left>=a.left-.5&&g.right<=a.right+.5&&g.top>=a.top-.5&&g.bottom<=a.bottom+.5,hit:e.contains(hit),line})}words.push([m[0],lines.size])}stats.push({words,glyphs,lines:new Set(glyphs.map(g=>g.line)).size})}
   return{initial,focus,visible,stats,spill:port.scrollWidth-port.clientWidth,doc:document.documentElement.scrollWidth-innerWidth};});
  await p.keyboard.press('Shift+Tab');a.ok(await summary.evaluate(e=>e===document.activeElement));await p.keyboard.press('Tab');a.ok(await refresh.evaluate(e=>e===document.activeElement));a.deepEqual(await p.evaluate(()=>activations),[]);a.equal(await p.locator('#draft').inputValue(),'Fictional unrelated draft');out.push({fixed,...result});
 }
 const [parent,next]=out;console.log('PROFILE_INSPECTION_WRAP',JSON.stringify({width,height,scale,dir,parent:{width:parent.initial.status.width,lines:parent.stats[0].lines,words:parent.stats[0].words},next:{width:next.initial.status.width,lines:next.stats[0].lines,words:next.stats[0].words}}));
 for(const result of out){a.ok(result.focus&&result.visible&&result.spill<=1&&result.doc<=1);a.deepEqual(result.stats.map(s=>s.glyphs.length),[41,7]);}
 a.ok(next.stats[0].words.every(w=>w[1]===1)&&next.stats[0].glyphs.every(g=>g.full&&g.hit),JSON.stringify(next.stats[0]));
 a.deepEqual([next.initial.button.width,next.initial.button.height],[parent.initial.button.width,parent.initial.button.height]);a.ok(next.stats[1].glyphs.every(g=>g.hit));
 // At 320×180, the existing 55px aperture is smaller than a 57px
 // Refresh font Range in both variants. This status fix must not worsen it.
 a.equal(next.stats[1].glyphs.filter(g=>g.full).length,parent.stats[1].glyphs.filter(g=>g.full).length);
 // Glyph shaping and punctuation vary by browser. Reproduce the collapsed
 // column, then require every word to remain intact in the visible copy.
 if(width===568&&scale===3){
  a.equal(parent.initial.status.width,0);
  a.ok(parent.stats[0].words.every(([,lines])=>lines>1));
  a.ok(next.stats[0].lines<=next.stats[0].words.length);
 }
 if(width===320&&scale===3){a.ok(next.stats[0].lines<parent.stats[0].lines);a.ok(parent.stats[0].words.some(w=>w[1]>1));}
 if(width===1180&&scale===1){const {fixed:f,...before}=parent,{fixed:g,...after}=next;a.deepEqual(after,before);}
 a.deepEqual(requests,[]);
});
