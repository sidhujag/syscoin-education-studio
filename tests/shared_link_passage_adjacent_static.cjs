// Detached native Shared Links reader. The exact production threadFiles and
// UI modules run against a supplied read-only metadata page. The unused media
// module is a rejecting test double; no external requests or link activation.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict'),{before,after,test}=require('node:test'),{chromium}=require('playwright-core');
const source=name=>fs.readFileSync(path.join(__dirname,'../portal',name),'utf8');
const css=source('style.css'),ui=source('ui.js'),shelf=source('thread-files.js');
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const width of [320,1180])for(const backward of [false,true])for(const mode of ['URL only','equal page','remove interior','insert interior','reorder interior','zero edge','outside','observed interior','external focus changed','external focus unaffected'])
test(`Shared Links detached adjacent passage ${width} ${backward?'backward':'forward'} ${mode}`,async t=>{
 const p=await browser.newPage({offline:true,serviceWorkers:'block',reducedMotion:'reduce',viewport:{width,height:760}});t.after(()=>p.close());
 const forbidden=[];await p.route('**/*',r=>{forbidden.push(r.request().url());return r.abort()});
 await p.setContent(`<!doctype html><html dir="ltr"><meta name="viewport" content="width=device-width,initial-scale=1"><style>${css}</style><p id="outside">Unrelated fictional reading passage</p><button id="outer" type="button">Outside reader</button><input id="outer-input" value="Fictional independent input"><main id="side-shared" style="overflow:auto;width:min(100%,460px);height:620px;padding:0 12px 12px" tabindex="-1"></main></html>`);
 await p.evaluate(async({ui,shelf,mode})=>{
  // Only the two import specifiers are redirected to local Blob modules.
  // The shelf and all display helpers otherwise remain byte-identical.
  const module=s=>URL.createObjectURL(new Blob([s],{type:'text/javascript'}));
  const helper=module(ui),media=module(`export const validMedia=()=>{throw Error('No media path allowed')}; export const isDocument=()=>{throw Error('No media path allowed')}; export const mediaViewer=()=>({reset(){},render(){throw Error('No media path allowed')}});`);
  const rewritten=shelf.replace('"./ui.js"',JSON.stringify(helper)).replace('"./media.js"',JSON.stringify(media));
  const {threadFiles,conversationReadOrder}=await import(module(rewritten));
  const ids=[84,82,80,78],members=['eng','dev-1','coordinator','dev-2'],names=['Sam','Alex Reed','Aster','Lee'];
  const rows=ids.map((id,i)=>({id,member_id:members[i],created_at:1799999900-i*2,links:[`https://example.invalid/reference-${id}`]}));
  if(mode==='reorder interior')rows[1].links.push('https://example.invalid/reference-82-second');
  // A readable group may retain events from several active and former agents.
  // Active agents have no returned byline. An accepted later source can
  // identify the final stored name of a formerly active author while this
  // detached reader still holds the prior roster display.
  const currentAuthors=new Map(members.map((id,i)=>[id,names[i]])),formerAuthors=new Map();
  const acceptedFormer=member=>{
   if(!currentAuthors.has(member))throw Error('Expected prior active group author');
   const finalName='Updated fictional reader';
   currentAuthors.set(member,finalName);
   formerAuthors.set(member,currentAuthors.get(member));currentAuthors.delete(member);
  };
  const project=row=>{
   if(!currentAuthors.has(row.member_id)&&!formerAuthors.has(row.member_id))throw Error('Unknown group source');
   return {...row,links:[...row.links],...(formerAuthors.has(row.member_id)?{byline:formerAuthors.get(row.member_id)}:{})};
  };
  const calls=[],root=document.getElementById('side-shared');
  const shelfReader=threadFiles({root,name:id=>names[members.indexOf(id)],jump(){throw Error('No message action allowed')},api:async(op,body,query)=>{
   if(op!=='thread_files'||body!==null)throw Error('No operation allowed');
   const args=new URLSearchParams(query.replace(/^&/,'')),category=args.get('category');
   if(args.get('member')!=='group:7'||args.has('before')||!['media','links'].includes(category))throw Error('Unexpected metadata page');
   calls.push(category);return {thread:'group:7',category,items:category==='links'?rows.map(project):[],before:0};
  }});
  window.fixture={rows,calls,shelfReader,conversationReadOrder,acceptedFormer,formerAuthors,currentAuthors};await shelfReader.open('group:7');
 },{ui,shelf,mode});
 const tab=p.locator('.shelf-tab[data-category="links"]');await tab.focus();await tab.press('Enter');
 const list=p.locator('.shelf-list[data-category="links"]');await list.locator('.shelf-entry').nth(mode==='reorder interior'?4:3).waitFor();await p.waitForSelector('.shelf-panel[aria-busy="false"]');
 if(mode==='outside')await p.locator('#outer').focus();
 if(mode.startsWith('external focus')){await p.locator('#outer-input').focus();await p.locator('#outer-input').evaluate(e=>e.setSelectionRange(2,8,'backward'));}
 const before=await list.evaluate((el,{backward,mode})=>{
  const rows=[...el.children],byline=row=>row.querySelector('.shelf-jump').firstChild,url=row=>row.querySelector('.shelf-link small').firstChild;
  let start=byline(rows[0]),end=url(rows.find(row=>row.dataset.event==='80')),a=1,b=end.length;
  if(mode==='URL only'){start=end=url(rows[0]);a=4;b=end.length-2;}
  if(mode==='zero edge')a=start.length;
  if(mode==='outside'){start=end=document.getElementById('outside').firstChild;a=2;b=20;}
  const s=getSelection();if(backward)s.setBaseAndExtent(end,b,start,a);else s.setBaseAndExtent(start,a,end,b);
  const r=s.getRangeAt(0),positives=[],walker=document.createTreeWalker(mode==='outside'?document.getElementById('outside'):el,NodeFilter.SHOW_TEXT);
  for(let n=walker.nextNode();n;n=walker.nextNode())if(r.intersectsNode(n)){
   const left=n===r.startContainer?r.startOffset:0,right=n===r.endContainer?r.endOffset:n.length;
   if(right>left)positives.push([n.parentElement.closest('.shelf-entry')?.dataset.event??'outside',n.data.slice(left,right)]);
  }
  const changes=[];new MutationObserver(entries=>changes.push(...entries.map(e=>e.type))).observe(el,{subtree:true,childList:true,characterData:true,attributes:true});
  const input=document.getElementById("outer-input"),caret=[input.value,input.selectionStart,input.selectionEnd,input.selectionDirection];
  window.held={rows,byline:rows.map(byline),url:rows.map(url),anchor:s.anchorNode,focus:s.focusNode,a:s.anchorOffset,b:s.focusOffset,active:document.activeElement,changes};
  return {copy:s.toString(),positive:r.toString(),positives,exact:s.anchorNode===(backward?end:start)&&s.focusNode===(backward?start:end),collapsed:s.isCollapsed,caret,active:document.activeElement.dataset.category||document.activeElement.id,order:rows.map(row=>[row.dataset.event,url(row).data])};
 },{backward,mode});
 assert.ok(before.exact&&!before.collapsed&&before.copy&&before.positives.length,JSON.stringify(before));
 assert.equal(before.active,mode==='outside'?'outer':mode.startsWith('external focus')?'outer-input':'links');
 if(mode==='URL only')assert.deepEqual(before.positives.map(x=>x[0]),['84']);
 else if(mode==='zero edge')assert.ok(!before.positives.some(x=>x[0]==='84')&&before.positives.some(x=>x[0]==='82'),JSON.stringify(before));
 else if(mode==='outside')assert.deepEqual(before.positives.map(x=>x[0]),['outside']);
 else assert.ok(before.positives.some(x=>x[0]==='84')&&before.positives.some(x=>x[0]==='82')&&before.positives.some(x=>x[0]==='80'),JSON.stringify(before));
 await p.evaluate(async mode=>{
  const {rows,shelfReader,conversationReadOrder,acceptedFormer,formerAuthors,currentAuthors}=fixture;
  if(mode==='remove interior')rows.splice(1,1);
  else if(mode==='insert interior')rows.splice(1,0,{id:83,member_id:'eng',created_at:1799999899,links:['https://example.invalid/reference-83']});
  else if(mode==='reorder interior')rows[1].links.reverse();
  else if(mode==='observed interior'){
   const {id,member_id,created_at}=rows[1];acceptedFormer(member_id);
   // Exact display fields of the accepted group conversation: the
   // retained event and final former name, never a current member byline.
   shelfReader.observe({thread:'group:7',group:{id:7,title:'Fictional references',revision:2,members:[...currentAuthors.keys()]},
    items:[{id,member_id,created_at}],before:null,names:{[member_id]:formerAuthors.get(member_id)}},conversationReadOrder());return;
  }else if(mode==='external focus unaffected')acceptedFormer(rows[3].member_id);
  else if(mode!=='equal page')acceptedFormer(rows[0].member_id);
  await shelfReader.refresh(true);
 },mode);
 const after=await list.evaluate(el=>{
  const h=window.held,s=getSelection(),rows=[...el.children],byline=row=>row.querySelector('.shelf-jump').firstChild,url=row=>row.querySelector('.shelf-link small').firstChild;
  const first=byline(rows[0]),mapped=n=>n===h.byline[0]?first:n;
  const mappedOffsets=[h.anchor===h.byline[0]?first.length:h.a,h.focus===h.byline[0]?first.length:h.b];
  const input=document.getElementById("outer-input"),caret=[input.value,input.selectionStart,input.selectionEnd,input.selectionDirection];
  return {copy:s.toString(),collapsed:s.isCollapsed,caret,exact:s.anchorNode===h.anchor&&s.focusNode===h.focus&&s.anchorOffset===h.a&&s.focusOffset===h.b,
   mapped:s.anchorNode===mapped(h.anchor)&&s.focusNode===mapped(h.focus)&&s.anchorOffset===mappedOffsets[0]&&s.focusOffset===mappedOffsets[1],
   retained:h.rows.map(row=>row.isConnected),sameURLs:h.rows.map((row,i)=>row.isConnected&&url(row)===h.url[i]),active:document.activeElement===h.active,hasFocus:document.hasFocus(),order:rows.map(row=>[row.dataset.event,url(row).data]),
   labels:rows.map(row=>byline(row).data),calls:fixture.calls,changes:h.changes};
 });
 console.log('SHARED_LINK_ADJACENT',JSON.stringify({width,backward,mode,before,after}));
 assert.ok(after.active&&after.hasFocus,JSON.stringify(after));
 assert.deepEqual(after.calls,mode==='observed interior'?['media','links']:['media','links','links']);assert.deepEqual(forbidden,[]);
 const retained=mode==='remove interior'?[true,false,true,true]:before.order.map(()=>true);
 assert.deepEqual(after.retained,retained);assert.deepEqual(after.sameURLs,retained);
 if(mode==='insert interior')assert.deepEqual(after.order.map(x=>x[0]),['84','83','82','80','78']);
 else if(mode==='remove interior')assert.deepEqual(after.order.map(x=>x[0]),['84','80','78']);
 else if(mode==='reorder interior')assert.deepEqual(after.order,[before.order[0],before.order[2],before.order[1],...before.order.slice(3)]);
 else assert.deepEqual(after.order,before.order);
 if(mode==='URL only'||mode==='outside'||mode==='zero edge'||mode==='external focus changed')assert.ok(after.labels[0].startsWith('Updated fictional reader · '));
 if(mode==='external focus unaffected')assert.ok(after.labels[3].startsWith('Updated fictional reader · '));
 if(mode.startsWith('external focus')){assert.deepEqual(after.caret.slice(0,3),before.caret.slice(0,3));if(before.caret[1]!==before.caret[2])assert.equal(after.caret[3],before.caret[3]);}
 if(mode==='observed interior')assert.ok(after.labels[1].startsWith('Updated fictional reader · '));
 if(mode==='equal page')assert.deepEqual(after.changes,[]);
 if(['remove interior','insert interior','reorder interior','observed interior','external focus changed'].includes(mode))assert.equal(after.copy,'');
 else if(mode==='zero edge')assert.ok(after.mapped&&!after.collapsed&&after.copy===before.copy,JSON.stringify(after));
 else assert.ok(after.exact&&!after.collapsed&&after.copy===before.copy,JSON.stringify(after));
});
