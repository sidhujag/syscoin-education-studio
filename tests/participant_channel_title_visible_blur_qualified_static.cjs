// Exact ordinary participant channel heading, synthetic accepted read-only
// display changes. No participant runtime, actual roster changes or reads.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict'),{test,before,after}=require('node:test'),{chromium}=require('playwright-core');
const read=n=>fs.readFileSync(path.join(__dirname,'../portal',n),'utf8'),src=read('participants.js'),css=read('style.css')+'\n'+read('participants.css'),ui='data:text/javascript;base64,'+Buffer.from(read('ui.js')).toString('base64');
const cut=(a,b)=>{const i=src.indexOf(a),j=src.indexOf(b,i);assert.ok(i>=0&&j>i);return src.slice(i,j)};
const defs=cut('const paths={','function face(')+cut('  function focusNavigation(','  // A breakpoint')+cut('  function heading(','  const linkNotice=')+cut('  function updateChannelHeadingCaption(','  function renderInfo(')+cut('    function copyControl(','    function postRow(');
const updateStamp=cut('  const chatStamp=','  let channelLabels=');
const identify=cut('    const memberCount=','    el.append(identifyHeading(newHeader())'),refresh=cut('    function refreshHeading(){','    // A membership recheck');
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser.close());
for(const width of [390,1180])for(const backward of [false,true])for(const mode of ['unchanged title','changed title'])test('Participant exact visible unfocused channel title '+[width,backward,mode].join(' '),async t=>{
 const host=await browser.newPage({viewport:{width,height:760},offline:true,serviceWorkers:'block',reducedMotion:'reduce'});t.after(()=>host.close());
 const requests=[],errors=[];host.on('pageerror',e=>errors.push(e.message));await host.route('**/*',r=>{requests.push(r.request().url());return r.abort()});
 await host.setContent('<!doctype html><style>body{margin:0}iframe{display:block;width:100%;height:700px;border:0}button{height:44px}</style><button id=parent-focus type=button>Other region</button><iframe></iframe>');
 const frame=host.frames()[1];await frame.setContent('<!doctype html><html dir="ltr"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><main id="participant-home"><div class="ph-space"><div class="ph-main" tabindex="-1"><section class="ph-panel ph-chat"></section></div></div></main></html>');
 await frame.evaluate(async({ui,defs,identify,refresh,updateStamp})=>{
  const helpers=await import(ui),base=document.querySelector('.ph-main'),el=base.firstElementChild,activation=[];
  const initial={id:12,title:'Reading notes',revision:1,latest:44,updated_at:1800000000,app_revision:1,portrait_revision:1,members:['reader-a'],people:[]},directoryMembers=new Map([['reader-a',{id:'reader-a',name:'Fictional reader',role:'Reader'}]]);
  const make=Function('helpers','base','el','initial','directoryMembers','activation',`
    const {node,pathIcon,elementPlacement,button:baseButton,channelLabel,countLabel:count,line,authoredDisplayName,spliceSelectedText,copyChatLink}=helpers;
    const id=initial.id,thread=0,channelLabels=new Map(),entry={room:null};let headerVersion,channelRecord=initial;
    const channel=key=>key===id?channelRecord:null,session=()=>({role:'viewer'});
    const back=()=>activation.push('back'),showMenu=()=>activation.push('workspace'),inspect=()=>activation.push('people'),info=x=>x;
    ${defs}
    ${identify}
    ${refresh}
    el.append(identifyHeading(newHeader()),node('div','ph-notice'),node('div','ph-feed','Fictional plain reading context'));
    el.querySelector('.ph-feed').tabIndex=0;
    const projection=(current,overview)=>{
${updateStamp}
return chatStamp(current);};
    return {accept(next,role,name='Fictional reader'){const before=projection(channelRecord,{members:[...directoryMembers.values()]});channelRecord=next;directoryMembers.set('reader-a',{...directoryMembers.get('reader-a'),role,name});const after=projection(channelRecord,{members:[...directoryMembers.values()]});entry.room=next;refreshHeading();return {before,after,changed:before!==after};}};
  `)(helpers,base,el,initial,directoryMembers,activation);
  make.accept(initial,'Reader');base.focus();
  window.fixture={activation,initial,make,base,el,title:el.querySelector('h2'),header:el.firstElementChild,people:el.querySelector('.ph-people')};
  window.copyRecords=[];document.addEventListener('copy',e=>{copyRecords.push({trusted:e.isTrusted,text:getSelection().toString()});e.preventDefault()},true);
 },{ui,defs,identify,refresh,updateStamp});
 const title=frame.locator('#ph-current');await title.waitFor();
 const coords=await title.evaluate(e=>{
  const n=e.firstChild,pos=i=>{const r=new Range();r.setStart(n,i);r.setEnd(n,i+1);const q=r.getBoundingClientRect(),x=q.left+q.width*.25,y=q.top+q.height/2;return {x,y,hit:e.contains(document.elementFromPoint(x,y))&&!document.elementFromPoint(x,y).closest('button,a')};};
  return {from:pos(2),to:pos(n.length-2)};
 });
 assert.ok(coords.from.hit&&coords.to.hit,JSON.stringify(coords));const o=await host.locator('iframe').boundingBox(),a=backward?coords.to:coords.from,b=backward?coords.from:coords.to;
 await host.mouse.move(a.x+o.x,a.y+o.y);await host.mouse.down();await host.mouse.move(b.x+o.x,b.y+o.y,{steps:15});await host.mouse.up();
 const before=await frame.evaluate(()=>{const s=getSelection(),f=fixture;window.saved={anchor:s.anchorNode,focus:s.focusNode,a:s.anchorOffset,b:s.focusOffset};return {copy:s.toString(),collapsed:s.isCollapsed,direction:s.direction,range:s.rangeCount,hasFocus:document.hasFocus(),local:[f.base,f.title,document.body].includes(document.activeElement),inside:f.title.contains(s.anchorNode)&&f.title.contains(s.focusNode),title:f.title.textContent,caption:f.header.querySelector('small').textContent,people:f.people.getAttribute('aria-label')};});
 assert.ok(before.copy&&!before.collapsed&&before.range===1&&before.hasFocus&&before.local&&before.inside&&before.direction===(backward?'backward':'forward'),JSON.stringify({before,coords}));assert.equal(before.title,'# Reading notes');assert.equal(before.caption,'2 members · Studio channel');assert.equal(before.people,'People · 2 channel members');
 await host.keyboard.press('ControlOrMeta+c');await frame.waitForFunction(()=>copyRecords.length===1);assert.deepEqual(await frame.evaluate(()=>copyRecords),[{trusted:true,text:before.copy}]);
 await host.locator('#parent-focus').click();assert.equal(await host.evaluate(()=>document.activeElement.id),'parent-focus');
 const sample=()=>frame.evaluate(()=>{const s=getSelection(),v=saved,f=fixture,h=f.el.firstElementChild,title=h.querySelector('h2');return {copy:s.toString(),collapsed:s.isCollapsed,range:s.rangeCount,direction:s.direction,exact:s.anchorNode===v.anchor&&s.focusNode===v.focus&&s.anchorOffset===v.a&&s.focusOffset===v.b,hasFocus:document.hasFocus(),visibility:document.visibilityState,titleSame:title===f.title,title:title.textContent,caption:h.querySelector('small').textContent,people:h.querySelector('.ph-people').getAttribute('aria-label'),freshPeople:h.querySelector('.ph-people')!==f.people};});
 const blurred=await sample();assert.ok(!blurred.hasFocus&&blurred.visibility==='visible'&&blurred.exact&&blurred.copy===before.copy&&blurred.direction===before.direction,JSON.stringify(blurred));
 // Same room revision and identity, only current roster role display differs.
 // Changed-title control advances the coherent accepted room/directory revision.
 const accepted=await frame.evaluate(mode=>{const {initial,make}=fixture;return make.accept(mode==='changed title'?{...initial,title:'Research notes',revision:2}:initial,'Reviewer','Fictional reader updated');},mode);assert.ok(accepted.changed);const aStamp=JSON.parse(accepted.before),bStamp=JSON.parse(accepted.after);
 // These are ordinary channel visits. Check the new leading link anchor separately.
 assert.equal(aStamp.shift(),0);assert.equal(bStamp.shift(),0);
 assert.notDeepEqual(aStamp[6],bStamp[6]);if(mode==='unchanged title')assert.deepEqual(aStamp.slice(0,6),bStamp.slice(0,6));
 const after=await sample();assert.equal(await host.evaluate(()=>document.activeElement.id),'parent-focus');assert.ok(!after.hasFocus&&after.freshPeople);assert.equal(after.caption,before.caption);assert.equal(after.people,before.people);assert.equal(after.title,mode==='changed title'?'# Research notes':before.title);
 await host.keyboard.press('Tab');assert.ok(await frame.evaluate(()=>document.hasFocus()),'native Tab re-enters child');
 const refocused=await sample();
 if(refocused.copy){await host.keyboard.press('ControlOrMeta+c');await frame.waitForFunction(()=>copyRecords.length===2);assert.deepEqual(await frame.evaluate(()=>copyRecords),[{trusted:true,text:before.copy},{trusted:true,text:refocused.copy}]);}
 else assert.deepEqual(await frame.evaluate(()=>copyRecords),[{trusted:true,text:before.copy}]);
 console.log('PARTICIPANT_TITLE_VISIBLE_BLUR',JSON.stringify({width,backward,mode,accepted,before,blurred,after,refocused,copyRecords:await frame.evaluate(()=>copyRecords)}));
 assert.deepEqual(requests,[]);assert.deepEqual(errors,[]);assert.deepEqual(await frame.evaluate(()=>fixture.activation),[]);
 if(mode==='changed title'){assert.ok(!after.titleSame&&!refocused.titleSame);assert.equal(after.copy,'');assert.equal(refocused.copy,'');}
 else{assert.ok(after.titleSame&&refocused.titleSame&&after.exact&&refocused.exact&&!after.collapsed&&!refocused.collapsed);assert.equal(after.copy,before.copy);assert.equal(refocused.copy,before.copy);assert.equal(after.direction,before.direction);assert.equal(refocused.direction,before.direction);}
});
