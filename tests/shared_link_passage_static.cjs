// Detached native Shared Links reader. The exact production threadFiles and
// UI modules run against a supplied read-only metadata page. The unused media
// module is a rejecting test double; no external requests or link activation.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict'),{before,after,test}=require('node:test'),{chromium}=require('playwright-core');
const source=name=>fs.readFileSync(path.join(__dirname,'../portal',name),'utf8');
const css=source('style.css'),ui=source('ui.js'),shelf=source('thread-files.js');
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const width of [320,1180])for(const backward of [false,true])for(const mode of ['changed endpoint','changed interior','unaffected sibling'])
test(`Shared Links detached exact copied passage ${width} ${backward?'backward':'forward'} ${mode}`,async t=>{
 const p=await browser.newPage({offline:true,serviceWorkers:'block',reducedMotion:'reduce',viewport:{width,height:760}});t.after(()=>p.close());
 const forbidden=[];await p.route('**/*',r=>{forbidden.push(r.request().url());return r.abort()});
 await p.setContent(`<!doctype html><html dir="ltr"><meta name="viewport" content="width=device-width,initial-scale=1"><style>${css}</style><main id="side-shared" style="overflow:auto;width:min(100%,460px);height:680px;padding:0 12px 12px" tabindex="-1"></main></html>`);
 await p.evaluate(async({ui,shelf})=>{
  // Only the two import specifiers are redirected to local Blob modules.
  // The shelf and all display helpers otherwise remain byte-identical.
  const module=s=>URL.createObjectURL(new Blob([s],{type:'text/javascript'}));
  const helper=module(ui),media=module(`export const validMedia=()=>{throw Error('No media path allowed')}; export const isDocument=()=>{throw Error('No media path allowed')}; export const mediaViewer=()=>({reset(){},render(){throw Error('No media path allowed')}});`);
  const rewritten=shelf.replace('"./ui.js"',JSON.stringify(helper)).replace('"./media.js"',JSON.stringify(media));
  const {threadFiles}=await import(module(rewritten));
  const ids=[83,82,81,80],members=['eng','dev-1','coordinator','dev-2'],names=['Sam','Alex Reed','Aster','Lee'];
  const rows=ids.map((id,i)=>({id,member_id:members[i],created_at:1799999900-i,links:[`https://example.invalid/reference-${id}`]}));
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
  window.fixture={rows,calls,shelfReader,acceptedFormer};await shelfReader.open('group:7');
 },{ui,shelf});
 const tab=p.locator('.shelf-tab[data-category="links"]');await tab.focus();await tab.press('Enter');
 const list=p.locator('.shelf-list[data-category="links"]');await list.locator('.shelf-entry').nth(3).waitFor();await p.waitForSelector('.shelf-panel[aria-busy="false"]');
 const before=await list.evaluate((el,backward)=>{
  const rows=[...el.children],byline=rows.map(row=>row.querySelector('.shelf-jump').firstChild),url=rows.map(row=>row.querySelector('.shelf-link small').firstChild);
  const start=byline[0],end=url[2],a=1,b=end.length,s=getSelection();
  if(backward)s.setBaseAndExtent(end,b,start,a);else s.setBaseAndExtent(start,a,end,b);
  const r=s.getRangeAt(0),positives=[];for(const row of rows){const w=document.createTreeWalker(row,NodeFilter.SHOW_TEXT);for(let n=w.nextNode();n;n=w.nextNode())if(r.intersectsNode(n)){
   const left=n===r.startContainer?r.startOffset:0,right=n===r.endContainer?r.endOffset:n.length;if(right>left)positives.push([row.dataset.event,n.data.slice(left,right)]);
  }}
  const glyph=n=>{const q=new Range();q.setStart(n,2);q.setEnd(n,3);const g=q.getBoundingClientRect();return g.width>0&&g.height>0&&n.parentElement.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2));};
  window.held={rows,byline,url,selection:s,anchor:s.anchorNode,focus:s.focusNode,a:s.anchorOffset,b:s.focusOffset,copied:s.toString(),active:document.activeElement};
  return {copy:s.toString(),positive:r.toString(),positives,exact:s.anchorNode===(backward?end:start)&&s.focusNode===(backward?start:end),direction:[s.anchorOffset,s.focusOffset],collapsed:s.isCollapsed,active:document.activeElement.dataset.category,visible:[glyph(start),glyph(end)]};
 },backward);
 assert.ok(before.exact&&!before.collapsed&&before.copy&&before.active==='links'&&before.visible.every(Boolean),JSON.stringify(before));
 assert.ok(before.copy.includes('Alex Reed')&&before.copy.includes('reference-81')&&before.positives.some(x=>x[0]==='83'&&x[1].includes('am'))&&before.positives.some(x=>x[0]==='82'&&x[1].includes('Alex Reed'))&&!before.positives.some(x=>x[0]==='80'),JSON.stringify(before));
 const changed=mode==='changed endpoint'?0:mode==='changed interior'?1:3;
 await p.evaluate(async changed=>{fixture.acceptedFormer(fixture.rows[changed].member_id);await fixture.shelfReader.refresh(true);},changed);
 const after=await list.evaluate((el,changed)=>{
  const h=window.held,s=getSelection(),rows=[...el.children],byline=rows.map(row=>row.querySelector('.shelf-jump').firstChild);
  return {copy:s.toString(),collapsed:s.isCollapsed,range:s.rangeCount,exact:s.anchorNode===h.anchor&&s.focusNode===h.focus&&s.anchorOffset===h.a&&s.focusOffset===h.b,active:document.activeElement===h.active,rows:rows.map((row,i)=>row===h.rows[i]&&row.isConnected),byline:byline.map((n,i)=>n===h.byline[i]),urls:rows.map((row,i)=>row.querySelector('.shelf-link small').firstChild===h.url[i]),current:byline[changed].data,callOrder:fixture.calls,hasFocus:document.hasFocus()};
 },changed);
 console.log('SHARED_LINK_PASSAGE',JSON.stringify({width,backward,mode,before,after}));
 assert.ok(after.active&&after.rows.every(Boolean)&&after.urls.every(Boolean)&&after.hasFocus&&after.current.startsWith('Updated fictional reader · '),JSON.stringify(after));
 assert.deepEqual(after.byline,[0,1,2,3].map(i=>i!==changed));assert.deepEqual(after.callOrder,['media','links','links']);assert.deepEqual(forbidden,[]);
 if(mode==='unaffected sibling')assert.ok(after.exact&&!after.collapsed&&after.copy===before.copy,JSON.stringify(after));
 else assert.equal(after.copy,'','Changed positive contribution must retire the selected passage, not silently copy different or partial text');
});
