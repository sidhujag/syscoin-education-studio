// Detached ordinary participant plain body and accepted display-only author
// rename. No runtime, actual messages/roster operations, apps or media.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict'),{test,before,after}=require('node:test'),{chromium}=require('playwright-core');
const read=n=>fs.readFileSync(path.join(__dirname,'../portal',n),'utf8'),src=read('participants.js'),css=read('style.css')+'\n'+read('participants.css'),ui='data:text/javascript;base64,'+Buffer.from(read('ui.js')).toString('base64');
const cut=(a,b,source=src)=>{const i=source.indexOf(a),j=source.indexOf(b,i);assert.ok(i>=0&&j>i,a);return source.slice(i,j)};
const defs=cut('const paths={','function status(')+cut('function time(','function sameDocument(')+cut('function updateRows(','// A native Range')+cut('    function postButton(','    function rememberPostAction(');
// Keep the full post renderer and its real commands, including their own button helper.
const plain=cut('    function copyControl(','    function refreshHeading('),chat=read('chat.js');
const actions='data:text/javascript;base64,'+Buffer.from("import {node,button,pathIcon,elementPlacement} from '"+ui+"';\n"+
 cut('function messageMenu(','export function checkChannelButton(',chat)+cut('export function messageAction(','export function chatPanel(',chat)).toString('base64');
const draw=cut('    function drawRows(','      if(thread&&entry.root)display('),days=cut('      let day;\n      for(const post of items){','      if(!items.length&&!thread)rows.push(');
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser.close());
for(const width of [390,1180])for(const backward of [false,true])for(const mode of ['same body new byline','different source body'])test('Participant exact visible blur plain body '+[width,backward,mode].join(' '),async t=>{
 const host=await browser.newPage({viewport:{width,height:760},offline:true,serviceWorkers:'block',reducedMotion:'reduce'});t.after(()=>host.close());
 const requests=[],errors=[];host.on('pageerror',e=>errors.push(e.message));await host.route('**/*',r=>{requests.push(r.request().url());return r.abort()});
 await host.setContent('<!doctype html><style>body{margin:0}iframe{display:block;width:100%;height:700px;border:0}button{height:44px}</style><button id=parent-focus type=button>Other region</button><iframe></iframe>');
 const frame=host.frames()[1];await frame.setContent('<!doctype html><html dir="ltr"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><main id="participant-home"><div class="ph-space"><div class="ph-main"><section class="ph-panel ph-chat"><div class="ph-head"><h2>Reading notes</h2></div><div class="ph-feed" tabindex="0" aria-label="Channel messages"></div></section></div></div></main></html>');
 await frame.evaluate(async({ui,actions,defs,plain,draw,days})=>{
  const helpers={...await import(ui),...await import(actions)},feed=document.querySelector('.ph-feed'),activation=[];
  const initial={id:21,member_id:'reader-a',body:'Ordinary fictional reading passage.',created_at:1800000000};
  const make=Function('helpers','feed','activation','initial',`
   const {node,pathIcon,button:baseButton,avatarInitials,avatarHue,statusText,selectedChildRange,shortTimeFormatter,
          answerWithSources,copyChatLink,copyChatResponse,messageAction,responseActions}=helpers;
   const thread=0,anchor=0,id=12,entry={room:{id,members:['reader-a'],people:[]},root:null},overview={id:'synthetic-viewer'};
   const write={skip:node('small','','')};let items=[initial],drawn=new Map(),displayFormat,displayName='Fictional reader';
   const member=who=>who==='reader-a'?{id:who,name:displayName}:null,name=who=>member(who)?.name||'Past member';
   const inspect=()=>activation.push('inspect'),info=x=>x,chat=()=>null,apps=()=>null;
   // All inputs are plain text, no card, held state, document or preview.
   // A decorative local face has no image/portrait payload or request.
   const portrait=()=>null,paintPortrait=el=>el;
   ${defs}
   ${plain}
   ${draw}
     // Same accepted nonempty page, including the actual day divider.
     ${days}
     updateRows(feed,rows);drawn=next;
   }
   const clock=shortTimeFormatter();return {accept(post,label){items=[post];displayName=label;drawRows(clock,{items});}};
  `)(helpers,feed,activation,initial);
  make.accept(initial,'Fictional reader');feed.focus();
  const row=feed.querySelector('article[data-message]'),body=row.querySelector('.ph-body');
  window.fixture={initial,make,feed,row,body,author:row.querySelector('.ph-author'),activation};
  window.copyRecords=[];document.addEventListener('copy',e=>{copyRecords.push({trusted:e.isTrusted,text:getSelection().toString()});e.preventDefault()},true);
 },{ui,actions,defs,plain,draw,days});
 const body=frame.locator('.ph-body');await body.waitFor();
 const coords=await body.evaluate(e=>{const n=e.firstChild,pos=i=>{const r=new Range();r.setStart(n,i);r.setEnd(n,i+1);const q=r.getBoundingClientRect(),x=q.left+q.width*.25,y=q.top+q.height/2;return {x,y,hit:e.contains(document.elementFromPoint(x,y))&&!document.elementFromPoint(x,y).closest('button,a')};};return {from:pos(2),to:pos(18)};});
 assert.ok(coords.from.hit&&coords.to.hit,JSON.stringify(coords));const o=await host.locator('iframe').boundingBox(),a=backward?coords.to:coords.from,b=backward?coords.from:coords.to;
 await host.mouse.move(a.x+o.x,a.y+o.y);await host.mouse.down();await host.mouse.move(b.x+o.x,b.y+o.y,{steps:15});await host.mouse.up();
 const before=await frame.evaluate(()=>{const s=getSelection(),f=fixture;window.saved={anchor:s.anchorNode,focus:s.focusNode,a:s.anchorOffset,b:s.focusOffset};return {copy:s.toString(),collapsed:s.isCollapsed,direction:s.direction,range:s.rangeCount,hasFocus:document.hasFocus(),local:document.activeElement===document.body||f.feed.contains(document.activeElement),inside:f.body.contains(s.anchorNode)&&f.body.contains(s.focusNode),body:f.body.textContent,author:f.author.textContent};});
 assert.ok(before.copy&&!before.collapsed&&before.range===1&&before.hasFocus&&before.local&&before.inside&&before.direction===(backward?'backward':'forward'),JSON.stringify({coords,before}));assert.equal(before.author,'Fictional reader');
 await host.keyboard.press('ControlOrMeta+c');await frame.waitForFunction(()=>copyRecords.length===1);assert.deepEqual(await frame.evaluate(()=>copyRecords),[{trusted:true,text:before.copy}]);
 await host.locator('#parent-focus').click();assert.equal(await host.evaluate(()=>document.activeElement.id),'parent-focus');
 const sample=()=>frame.evaluate(()=>{const s=getSelection(),v=saved,f=fixture,row=f.feed.querySelector('article[data-message]'),body=row.querySelector('.ph-body'),author=row.querySelector('.ph-author');return {copy:s.toString(),collapsed:s.isCollapsed,range:s.rangeCount,direction:s.direction,exact:s.anchorNode===v.anchor&&s.focusNode===v.focus&&s.anchorOffset===v.a&&s.focusOffset===v.b,hasFocus:document.hasFocus(),visibility:document.visibilityState,rowSame:row===f.row,bodySame:body===f.body,body:body.textContent,author:author.textContent,freshAuthor:author!==f.author,key:row.dataset.message};});
 const blurred=await sample();assert.ok(!blurred.hasFocus&&blurred.visibility==='visible'&&blurred.exact&&blurred.copy===before.copy&&blurred.direction===before.direction,JSON.stringify(blurred));
 // Ordinary accepted same-message name change updates the exact version
 // projection without changing the body. The retirement control is a
 // different accepted source/key, not invented in-place message editing.
 await frame.evaluate(mode=>{const {initial,make}=fixture;make.accept(mode==='different source body'?{...initial,id:22,body:'Another fictional source passage.'}:initial,'Fictional renamed reader');},mode);
 const after=await sample();assert.equal(await host.evaluate(()=>document.activeElement.id),'parent-focus');assert.ok(!after.hasFocus&&after.freshAuthor);assert.equal(after.author,'Fictional renamed reader');assert.equal(after.body,mode==='different source body'?'Another fictional source passage.':before.body);assert.equal(after.key,mode==='different source body'?'22':'21');
 await host.keyboard.press('Tab');assert.ok(await frame.evaluate(()=>document.hasFocus()),'Native Tab re-enters child');
 const refocused=await sample();
 if(refocused.copy){await host.keyboard.press('ControlOrMeta+c');await frame.waitForFunction(()=>copyRecords.length===2);assert.deepEqual(await frame.evaluate(()=>copyRecords),[{trusted:true,text:before.copy},{trusted:true,text:refocused.copy}]);}
 else assert.deepEqual(await frame.evaluate(()=>copyRecords),[{trusted:true,text:before.copy}]);
 console.log('PARTICIPANT_BODY_VISIBLE_BLUR',JSON.stringify({width,backward,mode,before,blurred,after,refocused,copyRecords:await frame.evaluate(()=>copyRecords)}));
 assert.deepEqual(requests,[]);assert.deepEqual(errors,[]);assert.deepEqual(await frame.evaluate(()=>fixture.activation),[]);
 if(mode==='different source body'){assert.ok(!after.rowSame&&!after.bodySame&&!refocused.bodySame);assert.equal(after.copy,'');assert.equal(refocused.copy,'');}
 else{assert.ok(after.rowSame&&after.bodySame&&refocused.bodySame&&after.exact&&refocused.exact&&!after.collapsed&&!refocused.collapsed);assert.equal(after.copy,before.copy);assert.equal(refocused.copy,before.copy);assert.equal(after.direction,before.direction);assert.equal(refocused.direction,before.direction);}
});
