// Inert source-extracted row presentation; no portal modules, services, or controls activated.
const {before,after,test}=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),{chromium}=require('playwright-core');
const source=fs.readFileSync(process.env.STUDIO_OWNER_AGE_APP||path.join(__dirname,'../portal/app.js'),'utf8');
const css=fs.readFileSync(path.join(__dirname,'../portal/style.css'),'utf8');
const between=(start,end,from=0)=>{const a=source.indexOf(start,from),b=source.indexOf(end,a);assert.ok(a>=0&&b>a);return source.slice(a,b);};
const render=between('function listRow(', '// A refresh can replace the member buttons.');
const elapsed=between('function elapsed(t){','function avatar(');
const restore=between('  if(anchor.row){','  if(view!=="team")return;',source.indexOf('function restoreMemberFocus('));
let browser;
before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
for(const width of [320,1180])for(const mode of ['visible','deliberate offscreen','changed metadata'])test(`Owner activity clock-only row ${width} ${mode}`,async t=>{
  const p=await browser.newPage({viewport:{width,height:340},offline:true,serviceWorkers:'block'});t.after(()=>p.close());const requests=[];await p.route('**/*',r=>{requests.push(r.request().url());return r.abort()});
  await p.setContent(`<style>${css}</style><main class="shell"><section id="activity"><div class="columns" id="shared-activity"><section class="panel"><h2>Recent activity</h2><p>Fictional shared reading examples.</p><div id="timeline"></div></section></div></section></main>`);
  await p.evaluate(({render,restore,elapsed})=>{
    const $=id=>document.getElementById(id),node=(tag,cls='',text='')=>{const e=document.createElement(tag);e.className=cls;e.textContent=text;return e;};
    const setMemberName=(e,name)=>{e.textContent=name;return e;},avatar=()=>node('span','avatar','F'),inspect=()=>{throw Error('inert fixture must never activate a row');};
    const state={now:159},rows=Array.from({length:24},(_,i)=>['event:'+i,{id:'fictional-'+i,name:'Generic name',sector:'neutral'},'Fictional reading update '+i,100]);
    const draw=Function('$','node','setMemberName','avatar','inspect','state','owner',elapsed+render+';return sharedRows;')($,node,setMemberName,avatar,inspect,state,()=>true);
    const returnFocus=Function('$','view','anchor',restore);
    window.tickOwnerAge=(changed)=>{const focus=document.activeElement,section=focus.parentElement,anchor={section,row:focus.dataset.sharedRow,id:focus.dataset.member,top:focus.getBoundingClientRect().top};state.now=161;if(changed)rows[10][2]='Changed current reading update';if(draw('timeline',rows,'Empty'))returnFocus($,'activity',anchor);};
    draw('timeline',rows,'Empty');
  },{render,restore,elapsed});
  const row=p.locator('[data-shared-row="event:10"]');await row.evaluate(e=>{e.scrollIntoView({block:'center',behavior:'instant'});e.focus({preventScroll:true});});
  const measure=()=>row.evaluate(el=>{const r=el.getBoundingClientRect();return {focused:document.activeElement===el,top:r.top,bottom:r.bottom,y:scrollY,hit:el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),age:el.lastElementChild.textContent,title:el.querySelector('strong').textContent,member:el.dataset.member};});
  const first=await measure();assert.ok(first.focused&&first.hit&&first.top>=0&&first.bottom<=340,JSON.stringify(first));
  if(mode==='deliberate offscreen'){
    await p.mouse.move(width/2,170);
    await p.evaluate(y=>{
      window.ownerClockWheel=false;window.ownerClockEnd=false;
      window.addEventListener('wheel',e=>{if(e.isTrusted)window.ownerClockWheel=true;},{capture:true,passive:true});
      function settled(e){if(!e.isTrusted||!window.ownerClockWheel||scrollY<=y+100)return;window.ownerClockEnd=true;window.removeEventListener('scrollend',settled);}
      window.addEventListener('scrollend',settled);
    },first.y);
    await p.mouse.wheel(0,650);await p.waitForFunction(()=>window.ownerClockEnd);
    assert.ok(await p.evaluate(()=>window.ownerClockWheel));await p.waitForFunction(()=>document.querySelector('[data-shared-row="event:10"]').getBoundingClientRect().bottom<0);
  }
  const before=await measure();assert.ok(before.focused&&before.age==='Just now');if(mode==='deliberate offscreen')assert.ok(!before.hit&&before.bottom<0,JSON.stringify(before));
  const original=await row.elementHandle(),all=await p.locator('#timeline .lineitem').elementHandles();await p.evaluate(changed=>tickOwnerAge(changed),mode==='changed metadata');
  const after=await measure(),retained=(await Promise.all(all.map(e=>e.evaluate(el=>el.isConnected)))).filter(Boolean).length;
  console.log(JSON.stringify({width,mode,before,after,retained}));
  assert.equal(after.age,'1m ago');assert.equal(after.member,before.member);assert.ok(after.focused);
  if(mode==='changed metadata'){assert.equal(after.title,'Changed current reading update');assert.equal(await original.evaluate(e=>e.isConnected),false);assert.ok(after.hit&&after.top>=0&&after.bottom<=340);}
  else{assert.equal(after.title,before.title);assert.equal(retained,24);assert.ok(await original.evaluate(e=>e.isConnected));assert.equal(after.y,before.y);assert.equal(after.hit,before.hit);}
  assert.deepEqual(requests,[]);
});
