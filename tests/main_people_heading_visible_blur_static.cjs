// Exact detached People and main heading with genuinely visible unfocused child document.
// No app startup, actual data/read, action, service, or external request.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict'),{test,before,after}=require('node:test'),{chromium}=require('playwright-core');
const read=n=>fs.readFileSync(path.join(__dirname,'../portal',n),'utf8'),src=read('participants.js'),css=read('style.css')+'\n'+read('participants.css'),ui='data:text/javascript;base64,'+Buffer.from(read('ui.js')).toString('base64');
const cut=(a,b)=>{const i=src.indexOf(a),j=src.indexOf(b,i);assert.ok(i>=0&&j>i);return src.slice(i,j)};
const helpers=cut('const paths=','function face('),heading=cut('  function heading(','  function choose('),memberLabels=cut('  function memberLabels(','  // The default directory labels'),memberButton=cut('  function memberButton(','  function taskTitle('),human=cut('  function humanRow(','  function forget('),restore=cut('function restoreRowFocus(','\nfunction '),equal=cut('  function renderInfo(){','    this.version=signature;')+'    this.version=signature;return false;\n  }\n',channelName=src.match(/^  const channelName=.*;$/m)[0];
const updateName=src.includes('  function updateChannelHeadingCaption(')?'  function updateChannelHeadingCaption(':'  function updatePeopleHeadingCaption(';
const update=src.includes(updateName)?cut(updateName,'  function renderInfo(){'):'';
const identify=cut('    function identifyHeading(header){','    const newHeader=');
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser.close());
for(const [width,height,dir,forcedColors] of [[1180,760,'ltr','none'],[1280,760,'rtl','active']])for(const backward of [false,true])for(const transition of ['arrive','retire'])for(const mode of ['trusted-main-cross','trusted-post'])test('People and main visible-unfocused exact channel heading passage '+[width,backward,transition,mode].join(' '),async t=>{
 const host=await browser.newPage({viewport:{width,height},forcedColors,colorScheme:'dark',reducedMotion:'reduce',offline:true,serviceWorkers:'block'});t.after(()=>host.close());const errors=[],requests=[];host.on('pageerror',e=>errors.push(e.message));await host.route('**/*',r=>{requests.push(r.request().url());return r.abort()});
 await host.setContent('<!doctype html><style>body{margin:0}iframe{display:block;width:100%;height:700px;border:0}button{height:44px}</style><button id=parent-focus type=button>Other region</button><iframe></iframe>');
 const frame=host.frames()[1];assert.ok(frame);const p={evaluate:frame.evaluate.bind(frame),locator:frame.locator.bind(frame),waitForFunction:frame.waitForFunction.bind(frame),keyboard:host.keyboard,mouse:{move:(x,y,o)=>host.mouse.move(x,y+44,o),down:()=>host.mouse.down(),up:()=>host.mouse.up()}};
 await frame.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'\n#participant-home{--ph-top:0px}</style><main class="shell"><section id="participant-home"><div class="ph-space"><aside class="ph-sidebar" hidden></aside><div class="ph-main" hidden></div><div class="ph-side"><section class="ph-panel" aria-label="People"></section></div></div></section></main></html>');
 await p.evaluate(async({ui,helpers,heading,memberLabels,memberButton,human,restore,equal,update,channelName,identify,transition})=>{
  const u=await import(ui),side=document.querySelector('.ph-side > .ph-panel');
  const me={id:'human-'+'1'.repeat(32),name:'Marie Weber'},members=[{id:'ana',name:'Ana Cruz',role:'Product engineer'},{id:'kai',name:'Kai Lee',role:'Coordinator'}],channels=[{id:1,title:"Release planning",latest:42,revision:2,updated_at:1800000042},{id:2,title:transition==='retire'?'Release planning':'Design',latest:0,revision:7,updated_at:0}];
  const overview={...me,channels,members,tasks:[]},group={id:1,title:channels[0].title,revision:2,members:['ana','kai'],people:[me]};
  const model=Function('u','overview','group','side',`
    const {node,button:baseButton,pathIcon,avatarInitials,avatarHue,memberDisplayName,setMemberName,identitySuffixes,line,channelLabel,authoredDisplayName,channelDisambiguators,countLabel:count,fullyInReader:fullyVisible,readerBounds:visibleBounds,spliceSelectedText}=u;
    const owner={id:"owner",name:"Owner"},main={room:group},pages=[],directoryNames=new Map(),task=()=>null,member=id=>overview.members.find(p=>p.id===id),taskRow=()=>null;
    let channelLabels=channelDisambiguators(overview.channels);const thread=false,id=group.id,entry={room:group},channel=id=>overview.channels.find(g=>g.id===id),memberCount=()=>1+entry.room.members.length+entry.room.people.length;
    const forbidden=()=>{throw Error("No activation allowed")},back=forbidden,showMenu=forbidden,inspect=forbidden,info=forbidden,portrait=()=>null;
    const face=(name,id)=>{const e=node("span","post-face ph-face",avatarInitials(name));e.dataset.hue=avatarHue(id);e.ariaHidden="true";return e;};
    ${helpers}\n${heading}\n${memberLabels}\n${memberButton}\n${human}\n${restore}\n${channelName}\n${update}\n${equal}\n${identify}
    const head=heading("People",channelName(group),true),content=node("div","ph-content"),names=memberLabels(group.people);
    for(const p of [owner,...group.people])content.append(humanRow(p,names));for(const id of group.members)content.append(memberButton(member(id),names));
    side.append(head,content);
    const base=document.querySelector(".ph-main");let outside,header;
    if(innerWidth>1030){
      base.hidden=false;
      const panel=node("section","ph-panel ph-chat"),feed=node("div","ph-feed"),article=node("article","ph-post"),body=node("p","ph-body","The patch is ready to try.");header=identifyHeading(heading("","",false));
      article.append(body);feed.append(article);panel.append(header,feed);base.append(panel);
      outside=body;
    }
    const detail={el:side,type:"people"};renderInfo.call(detail);
    const version=detail.version;
    return {head,content,outside,header,refresh(transition){const neighbor=overview.channels[1];neighbor.title=transition==='arrive'?'Release planning':'Design';neighbor.revision++;channelLabels=channelDisambiguators(overview.channels);identifyHeading(header);renderInfo.call(detail);return detail.version===version;},equal(){identifyHeading(header);renderInfo.call(detail);}};
  `)(u,overview,group,side);
  window.held={...model,back:model.head.querySelector('button'),caption:model.head.querySelector('.ph-heading small'),title:model.head.querySelector('h2'),external:model.content.querySelector('.ph-member strong'),baseTitle:model.header.querySelector('h2'),baseCaption:model.header.querySelector('small')};
  window.copyRecords=[];window.clicks=[];document.addEventListener('copy',e=>{copyRecords.push({trusted:e.isTrusted,text:getSelection().toString()});e.preventDefault()},true);document.addEventListener('click',e=>{clicks.push({trusted:e.isTrusted,tag:e.target.tagName,control:!!e.target.closest('button,a,summary')});e.preventDefault()},true);
 },{ui,helpers,heading,memberLabels,memberButton,human,restore,equal,update,channelName,identify,transition});

 await p.locator('.ph-side .ph-head > button').focus();await p.keyboard.press('Tab');await p.keyboard.press('Shift+Tab');assert.ok(await p.evaluate(()=>held.back===document.activeElement&&held.back.matches(':focus-visible')));
 await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
 const expectedBase=transition==='retire'?'Channel #1 · 4 members · Studio channel':'4 members · Studio channel';
 assert.equal(await p.evaluate(()=>held.baseCaption.textContent),expectedBase);
 if(mode==='trusted-main-cross'||mode==='trusted-post'){
  const points=await p.evaluate(mode=>{const point=(e,i)=>{const n=e.firstChild,attempts=[];for(const at of [i-1,i]){const r=new Range();r.setStart(n,at);r.setEnd(n,at+1);for(const b of r.getClientRects())if(b.width&&b.height)for(const f of [.05,.25,.5,.75,.95]){const x=b.x+b.width*f,y=b.y+b.height/2,hit=document.elementFromPoint(x,y),caret=document.caretRangeFromPoint(x,y),same=caret?.startContainer===n,offset=caret?.startOffset;attempts.push({x,y,same,offset});if(e.contains(hit)&&!hit.closest('button,a,summary')&&same&&offset===i)return {x,y,hit:true,offset};}}return {hit:false,attempts};};return {a:point(mode==='trusted-post'?held.outside:held.baseTitle,2),b:point(held.caption,6)};},mode);
  assert.ok(points.a.hit&&points.b.hit,JSON.stringify(points));const a=backward?points.b:points.a,b=backward?points.a:points.b;await p.mouse.move(a.x,a.y);await p.mouse.down();await p.mouse.move(b.x,b.y,{steps:10});await p.mouse.up();
 }else await p.evaluate(({mode,backward})=>{const h=held,s=getSelection(),caption=h.baseCaption.firstChild,title=h.baseTitle.firstChild,post=h.outside.firstChild;
   let a,b,from,to;
   if(mode==='status-suffix'){a=b=caption;from=caption.data.indexOf('4 members');to=caption.length;}
   else if(mode==='zero-before'){a=title;b=caption;from=2;to=0;}
   else if(mode==='zero-after'){a=caption;b=post;from=caption.length;to=8;}
   else if(mode==='marker'){a=b=caption;from=0;to='Channel #1'.length;}
   else{a=b=post;from=2;to=8;}
   s.setBaseAndExtent(backward?b:a,backward?to:from,backward?a:b,backward?from:to);
 },{mode,backward});
 const before=await p.evaluate(()=>{const s=getSelection(),h=held;h.saved={anchor:s.anchorNode,focus:s.focusNode,a:s.anchorOffset,b:s.focusOffset,active:document.activeElement,copy:s.toString(),direction:s.direction,base:h.baseCaption.textContent,baseText:h.baseCaption.firstChild,sideText:h.caption.firstChild,rows:[...h.content.children]};return {copy:s.toString(),direction:s.direction,base:h.saved.base,side:h.caption.textContent,offsets:[s.anchorOffset,s.focusOffset],anchors:[s.anchorNode===h.baseTitle.firstChild?'baseTitle':s.anchorNode===h.outside.firstChild?'post':s.anchorNode===h.caption.firstChild?'side':null,s.focusNode===h.baseTitle.firstChild?'baseTitle':s.focusNode===h.outside.firstChild?'post':s.focusNode===h.caption.firstChild?'side':null],active:document.activeElement.ariaLabel||document.activeElement.tagName,clicks};});
 assert.ok(before.copy&&before.direction===(backward?'backward':'forward'),JSON.stringify(before));assert.ok(before.clicks.every(x=>!x.control));if(mode==='trusted-main-cross'){assert.deepEqual(before.anchors,backward?['side','baseTitle']:['baseTitle','side']);assert.deepEqual(before.offsets,backward?[6,2]:[2,6]);assert.match(before.copy,/Release planning[\s\S]*4 members[\s\S]*People[\s\S]*#Rele/);}if(mode==='trusted-post')assert.match(before.copy,/patch is ready[\s\S]*People[\s\S]*#Rele/);if(mode==='marker')assert.equal(before.copy,'Channel #1');
 await p.keyboard.press('ControlOrMeta+c');await p.waitForFunction(()=>copyRecords.length===1);assert.deepEqual(await p.evaluate(()=>copyRecords),[{trusted:true,text:before.copy}]);
 // A real trusted click focuses the parent while the child remains visible.
 await host.locator('#parent-focus').click();
 assert.equal(await host.evaluate(()=>document.activeElement.id),'parent-focus');
 const blurred=await p.evaluate(()=>{const s=getSelection(),h=held;return {focus:document.hasFocus(),visible:document.visibilityState,copy:s.toString(),direction:s.direction,nodes:s.anchorNode===h.saved.anchor&&s.focusNode===h.saved.focus,offsets:[s.anchorOffset,s.focusOffset]};});
 assert.deepEqual(blurred,{focus:false,visible:'visible',copy:before.copy,direction:before.direction,nodes:true,offsets:before.offsets});
 const after=await p.evaluate(transition=>{const h=held,s=getSelection();let clears=0,restores=0,queries=0;const clear=s.removeAllRanges.bind(s),restore=s.setBaseAndExtent.bind(s),get=document.getSelection.bind(document);s.removeAllRanges=(...args)=>{clears++;return clear(...args)};s.setBaseAndExtent=(...args)=>{restores++;return restore(...args)};document.getSelection=()=>{queries++;return get();};const watch=new MutationObserver(()=>{});watch.observe(h.header,{subtree:true,characterData:true,childList:true});watch.observe(h.head,{subtree:true,characterData:true,childList:true});let stable,changed,equal;try{stable=h.refresh(transition);changed={queries,writes:watch.takeRecords().length,clears,restores};queries=0;h.equal();equal={queries,writes:watch.takeRecords().length};}finally{document.getSelection=get;s.removeAllRanges=clear;s.setBaseAndExtent=restore;watch.disconnect();}return {stable,changed,equal,copy:s.toString(),direction:s.direction,collapsed:s.isCollapsed,nodes:s.anchorNode===h.saved.anchor&&s.focusNode===h.saved.focus,offsets:[s.anchorOffset,s.focusOffset],active:document.activeElement===h.saved.active,base:h.baseCaption.textContent,side:h.caption.textContent,baseSame:h.baseCaption.firstChild===h.saved.baseText,sideSame:h.caption.firstChild===h.saved.sideText,sameRows:h.saved.rows.every((n,i)=>n===h.content.children[i]),clicks};},transition);
 assert.equal(await host.evaluate(()=>document.activeElement.id),'parent-focus');
 assert.deepEqual(await p.evaluate(()=>({focus:document.hasFocus(),visible:document.visibilityState})),{focus:false,visible:'visible'});
 await host.keyboard.press('Tab');
 assert.ok(await p.evaluate(()=>document.hasFocus()),'Native Tab re-enters child');
 const refocused=await p.evaluate(()=>{const s=getSelection(),h=held;return {copy:s.toString(),direction:s.direction,nodes:s.anchorNode===h.saved.anchor&&s.focusNode===h.saved.focus,offsets:[s.anchorOffset,s.focusOffset]};});
 assert.equal(refocused.copy,after.copy);
 if(after.copy){assert.equal(refocused.direction,before.direction);assert.ok(refocused.nodes);assert.deepEqual(refocused.offsets,after.offsets);await p.keyboard.press('ControlOrMeta+c');await p.waitForFunction(()=>copyRecords.length===2);assert.deepEqual(await p.evaluate(()=>copyRecords),[{trusted:true,text:before.copy},{trusted:true,text:after.copy}]);}
 else assert.deepEqual(await p.evaluate(()=>copyRecords),[{trusted:true,text:before.copy}]);
 console.log('MAIN_PEOPLE_HEADING_VISIBLE_BLUR',JSON.stringify({width,backward,transition,mode,before,blurred,after,refocused,copyRecords:await p.evaluate(()=>copyRecords)}));
 assert.ok(after.stable&&after.active&&after.sameRows);assert.deepEqual(after.equal,{queries:0,writes:0});
 assert.equal(after.base,transition==='arrive'?'Channel #1 · 4 members · Studio channel':'4 members · Studio channel');assert.equal(after.side,transition==='arrive'?'#Release planning · Channel #1':'#Release planning');
 if(mode==='marker'||mode==='trusted-main-cross')assert.equal(after.copy,'');else{assert.equal(after.copy,before.copy);assert.equal(after.direction,before.direction);assert.ok(after.nodes);const delta=after.base.length-before.base.length;assert.deepEqual(after.offsets,before.offsets.map((n,i)=>mode==='status-suffix'||mode==='zero-after'&&(backward?i===1:i===0)?n+delta:n));}
 if(mode==='external')assert.equal(after.changed.clears+after.changed.restores,0);
 assert.deepEqual(errors,[]);assert.deepEqual(requests,[]);assert.ok(after.clicks.every(x=>!x.control));
});
