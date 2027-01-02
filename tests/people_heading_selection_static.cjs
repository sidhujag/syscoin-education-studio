// Exact detached People detail heading, ordinary fictional channel metadata.
// No app startup, actual data/read, action, service, or external request.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict'),{test,before,after}=require('node:test'),{chromium}=require('playwright-core');
const read=n=>fs.readFileSync(path.join(__dirname,'../portal',n),'utf8'),src=read('participants.js'),css=read('style.css')+'\n'+read('participants.css'),ui='data:text/javascript;base64,'+Buffer.from(read('ui.js')).toString('base64');
const cut=(a,b)=>{const i=src.indexOf(a),j=src.indexOf(b,i);assert.ok(i>=0&&j>i);return src.slice(i,j)};
const helpers=cut('const paths=','function face('),heading=cut('  function heading(','  function choose('),memberLabels=cut('  function memberLabels(','  // The default directory labels'),memberButton=cut('  function memberButton(','  function taskTitle('),human=cut('  function humanRow(','  function forget('),restore=cut('function restoreRowFocus(','\nfunction '),equal=cut('  function renderInfo(){','    this.version=signature;')+'    this.version=signature;return false;\n  }\n',channelName=src.match(/^  const channelName=.*;$/m)[0];
const updateName=src.includes('  function updateChannelHeadingCaption(')?'  function updateChannelHeadingCaption(':'  function updatePeopleHeadingCaption(';
const update=src.includes(updateName)?cut(updateName,'  function renderInfo(){'):'';
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser.close());
for(const [width,height,dir,forcedColors] of [[390,640,'rtl','active'],[1180,640,'ltr','none']])for(const backward of [false,true])for(const [transition,mode] of [['arrive','title'],['retire','title'],['retire','marker'],['arrive','zero-end'],['retire','external'],['arrive','cross-marker'],['retire','zero-after'],...(width===1180?[['retire','trusted-cross'],['arrive','trusted-cross'],['retire','external-pane'],['arrive','external-span'],['retire','external-active'],['retire','trusted-pane'],['arrive','trusted-pane']]:[])])test('People exact channel heading passage '+[width,backward,transition,mode].join(' '),async t=>{
 const p=await browser.newPage({viewport:{width,height},forcedColors,colorScheme:'dark',reducedMotion:'reduce',offline:true,serviceWorkers:'block'});t.after(()=>p.close());const errors=[],requests=[];p.on('pageerror',e=>errors.push(e.message));await p.route('**/*',r=>{requests.push(r.request().url());return r.abort()});
 await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'\n#participant-home{--ph-top:0px}</style><main class="shell"><section id="participant-home"><div class="ph-space"><aside class="ph-sidebar" hidden></aside><div class="ph-main" hidden></div><div class="ph-side"><section class="ph-panel" aria-label="People"></section></div></div></section></main></html>');
 await p.evaluate(async({ui,helpers,heading,memberLabels,memberButton,human,restore,equal,update,channelName,transition})=>{
  const u=await import(ui),side=document.querySelector('.ph-side > .ph-panel');
  const me={id:'human-'+'1'.repeat(32),name:'Marie Weber'},members=[{id:'ana',name:'Ana Cruz',role:'Product engineer'},{id:'kai',name:'Kai Lee',role:'Coordinator'}],channels=[{id:1,title:"Release planning",latest:42,revision:2,updated_at:1800000042},{id:2,title:transition==='retire'?'Release planning':'Design',latest:0,revision:7,updated_at:0}];
  const overview={...me,channels,members,tasks:[]},group={id:1,title:channels[0].title,revision:2,members:['ana','kai'],people:[me]};
  const model=Function('u','overview','group','side',`
    const {node,button:baseButton,pathIcon,avatarInitials,avatarHue,memberDisplayName,setMemberName,identitySuffixes,line,channelLabel,authoredDisplayName,channelDisambiguators,fullyInReader:fullyVisible,readerBounds:visibleBounds,spliceSelectedText}=u;
    const owner={id:"owner",name:"Owner"},main={room:group},pages=[],directoryNames=new Map(),task=()=>null,member=id=>overview.members.find(p=>p.id===id),taskRow=()=>null;
    let channelLabels=channelDisambiguators(overview.channels);
    const forbidden=()=>{throw Error("No activation allowed")},back=forbidden,showMenu=forbidden,inspect=forbidden,info=forbidden,portrait=()=>null;
    const face=(name,id)=>{const e=node("span","post-face ph-face",avatarInitials(name));e.dataset.hue=avatarHue(id);e.ariaHidden="true";return e;};
    ${helpers}\n${heading}\n${memberLabels}\n${memberButton}\n${human}\n${restore}\n${channelName}\n${update}\n${equal}
    const head=heading("People",channelName(group),true),content=node("div","ph-content"),names=memberLabels(group.people);
    for(const p of [owner,...group.people])content.append(humanRow(p,names));for(const id of group.members)content.append(memberButton(member(id),names));
    side.append(head,content);
    const base=document.querySelector(".ph-main");let outside;
    if(innerWidth>1030){
      base.hidden=false;
      const panel=node("section","ph-panel ph-chat"),header=heading(channelLabel(group.title,"# "),"5 members · Studio channel",false),feed=node("div","ph-feed"),article=node("article","ph-post"),body=node("p","ph-body","The patch is ready to try.");
      article.append(body);feed.append(article);panel.append(header,feed);base.append(panel);
      outside=body;
    }
    const detail={el:side,type:"people"};renderInfo.call(detail);
    const version=detail.version;
    return {head,content,outside,refresh(transition){const neighbor=overview.channels[1];neighbor.title=transition==='arrive'?'Release planning':'Design';neighbor.revision++;channelLabels=channelDisambiguators(overview.channels);renderInfo.call(detail);return detail.version===version;}};
  `)(u,overview,group,side);
  window.held={...model,back:model.head.querySelector('button'),caption:model.head.querySelector('.ph-heading small'),title:model.head.querySelector('h2'),external:model.content.querySelector('.ph-member strong')};
  window.copyRecords=[];window.clicks=[];document.addEventListener('copy',e=>{copyRecords.push({trusted:e.isTrusted,text:getSelection().toString()});e.preventDefault()},true);document.addEventListener('click',e=>{clicks.push({trusted:e.isTrusted,tag:e.target.tagName,control:!!e.target.closest('button,a,summary')});e.preventDefault()},true);
 },{ui,helpers,heading,memberLabels,memberButton,human,restore,equal,update,channelName,transition});
 await p.locator('.ph-side .ph-head > button').focus();await p.keyboard.press('Tab');await p.keyboard.press('Shift+Tab');assert.ok(await p.evaluate(()=>document.activeElement===held.back&&held.back.matches(':focus-visible')));
 await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
 if(mode==='trusted-cross'||mode==='trusted-pane'){
  const points=await p.evaluate(mode=>{const point=(e,i)=>{const n=e.firstChild,r=new Range();r.setStart(n,i);r.setEnd(n,i+1);const b=r.getBoundingClientRect(),x=b.x+b.width*.25,y=b.y+b.height/2,hit=document.elementFromPoint(x,y);return {x,y,hit:e.contains(hit)&&!hit.closest('button,a,summary')};};return {a:point(mode==='trusted-pane'?held.outside:held.title,1),b:point(held.caption,8)};},mode);
  assert.ok(points.a.hit&&points.b.hit,JSON.stringify(points));const a=backward?points.b:points.a,b=backward?points.a:points.b;await p.mouse.move(a.x,a.y);await p.mouse.down();await p.mouse.move(b.x,b.y,{steps:10});await p.mouse.up();
 }else await p.evaluate(({mode,backward})=>{if(mode==='external-active'){const h=document.querySelector('.ph-main h2');h.tabIndex=-1;h.focus();}const n=['external-pane','external-span'].includes(mode)?held.outside.firstChild:mode==='external'?held.external.firstChild:held.caption.firstChild,s=getSelection(),cross=['cross-marker','zero-after'].includes(mode),end=mode==='external-span'?held.caption.firstChild:cross?held.external.firstChild:n,a=mode==='marker'?n.data.indexOf('Channel #'):mode==='external'?0:mode==='zero-after'?n.length:2,b=mode==='marker'?n.length:mode==='zero-end'?'#Release planning'.length:Math.min(end.length,8);s.setBaseAndExtent(backward?end:n,backward?b:a,backward?n:end,backward?a:b);},{mode,backward});
 const before=await p.evaluate(()=>{const s=getSelection(),h=held;h.saved={anchor:s.anchorNode,focus:s.focusNode,a:s.anchorOffset,b:s.focusOffset,active:document.activeElement,copy:s.toString(),direction:s.direction,caption:h.caption.textContent,text:h.caption.firstChild,rows:[...h.content.children]};return {copy:s.toString(),direction:s.direction,caption:h.caption.textContent,active:document.activeElement.ariaLabel||document.activeElement.tagName,clicks};});
 assert.ok(before.copy);assert.equal(before.direction,backward?'backward':'forward');assert.ok(before.clicks.every(x=>!x.control));if(mode==='trusted-cross'||mode==='trusted-pane')assert.match(before.copy,/eople[\s\S]*Releas/);if(mode==='marker')assert.equal(before.copy,'Channel #1');
 await p.keyboard.press('ControlOrMeta+c');await p.waitForFunction(()=>copyRecords.length===1);assert.deepEqual(await p.evaluate(()=>copyRecords),[{trusted:true,text:before.copy}]);
 const after=await p.evaluate(transition=>{const h=held,s=getSelection();let clears=0,restores=0;const clear=s.removeAllRanges.bind(s),restore=s.setBaseAndExtent.bind(s);s.removeAllRanges=(...args)=>{clears++;return clear(...args)};s.setBaseAndExtent=(...args)=>{restores++;return restore(...args)};let stable;try{stable=h.refresh(transition);}finally{s.removeAllRanges=clear;s.setBaseAndExtent=restore;}return {stable,clears,restores,copy:s.toString(),direction:s.direction,collapsed:s.isCollapsed,exact:s.anchorNode===h.saved.anchor&&s.focusNode===h.saved.focus&&s.anchorOffset===h.saved.a&&s.focusOffset===h.saved.b,active:document.activeElement===h.saved.active,caption:h.caption.textContent,sameText:h.caption.firstChild===h.saved.text,zeroAfter:s.anchorNode===h.saved.anchor&&s.focusNode===h.saved.focus&&(s.anchorNode===h.saved.text?s.anchorOffset===h.caption.textContent.length:s.anchorOffset===h.saved.a)&&(s.focusNode===h.saved.text?s.focusOffset===h.caption.textContent.length:s.focusOffset===h.saved.b),sameRows:h.saved.rows.every((n,i)=>n===h.content.children[i]),clicks};},transition);
 if(after.copy){await p.keyboard.press('ControlOrMeta+c');await p.waitForFunction(()=>copyRecords.length===2);assert.deepEqual(await p.evaluate(()=>copyRecords),[{trusted:true,text:before.copy},{trusted:true,text:after.copy}]);}
 console.log('PEOPLE_HEADING_SELECTION',JSON.stringify({width,backward,transition,mode,before,after,copyRecords:await p.evaluate(()=>copyRecords)}));
 assert.ok(after.stable&&after.active&&after.sameRows);
 assert.equal(after.caption,transition==='arrive'?'#Release planning · Channel #1':'#Release planning');
 if(mode==='external-pane'){assert.equal(after.clears+after.restores,0,'Disjoint external selection must not be explicitly changed');assert.equal(after.copy,before.copy);assert.ok(after.exact);}else if(mode==='marker'||mode==='cross-marker')assert.equal(after.copy,'');else {assert.equal(after.copy,before.copy,'Unchanged positive reading must remain exact');assert.equal(after.direction,before.direction);assert.ok(mode==='zero-after'?after.zeroAfter:after.exact);}
 assert.deepEqual(errors,[]);assert.deepEqual(requests,[]);assert.ok(after.clicks.every(x=>!x.control));
});
