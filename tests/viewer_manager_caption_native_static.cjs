// Exact detached viewer directory display functions; no app startup or
// member/contact/authority action. All card callbacks reject if activated.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict'),{test,before,after}=require('node:test'),{chromium}=require('playwright-core');
const portal=path.resolve(__dirname,'../portal'),read=n=>fs.readFileSync(path.join(portal,n),'utf8');
const app=read('app.js'),ui=read('ui.js'),html=read('index.html');
const take=(s,a,b)=>{const i=s.indexOf(a),j=s.indexOf(b,i+a.length);assert.ok(i>=0&&j>i,a);return s.slice(i,j)};
const declarations=[
take(app,'const directReports=','let messageCursor='),
take(app,'function elapsed(','function hasActivitySignal('),
take(app,'function reportedActivity(','// Compare the complete visible hierarchy'),
take(app,'function directory(passive=false)','const narrowRoster=')
].join('\n');
const markup=take(html,'<div id="directory">','</section>\n<section id="channels"');
const css=['style.css','team-board.css','portraits.css'].map(read).join('\n');
const sourceURL='data:text/javascript;base64,'+Buffer.from(ui).toString('base64');
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const [width,height,scale,dir,forcedColors] of [[240,400,3,'rtl','active'],[320,340,3,'ltr','active'],[390,400,2,'rtl','none'],[390,760,1,'ltr','none'],[820,460,2,'rtl','active'],[1180,760,1,'ltr','none']])test('Viewer manager attribution '+[width,height,scale,dir,forcedColors].join(' '),async t=>{
 const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:'block',reducedMotion:'reduce',forcedColors,hasTouch:true});t.after(()=>p.close());
 const requests=[],errors=[];await p.route('**/*',r=>{requests.push(r.request().url());return r.abort()});p.on('pageerror',e=>errors.push(e.message));
 await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><main class="shell"><section id="team" aria-label="Organization">'+markup+'</section></main><div id="alert"></div></html>');
 const initial=await p.evaluate(async({sourceURL,declarations,scale})=>{
  const u=await import(sourceURL);
  const people=[
   {id:'coordinator',name:'Morgan',rank:'coordinator',role:'Coordinator',sector:'studio'},
   {id:'lead-a',name:'Alex',role:'Lead',sector:'studio',manager_id:'coordinator'},
   {id:'lead-b',name:'Alex',role:'Lead',sector:'studio',manager_id:'coordinator'},
   {id:'lead-c',name:'Alex',role:'Reviewer',sector:'studio',manager_id:'coordinator'},
   {id:'lead-d',name:'Riley',role:'Lead',sector:'studio',manager_id:'coordinator'},
   {id:'child-a',name:'Reader Ada',role:'Reader',sector:'studio',manager_id:'lead-a',last_at:1799999900},
   {id:'child-b',name:'Reader Bea',role:'Reader',sector:'studio',manager_id:'lead-b',last_at:1799999900},
   {id:'child-c',name:'Reader Cia',role:'Reader',sector:'studio',manager_id:'lead-c',last_at:1799999900},
   {id:'child-d',name:'Reader Dia',role:'Reader',sector:'studio',manager_id:'lead-d',last_at:1799999900}
  ];
  window.actions=[];const forbidden=()=>{actions.push('activation');throw Error('No activation')};
  const make=Function('u','people','forbidden',`
 const {$,node,text,memberRole,memberIdentity,memberDisplayName,setMemberName,avatarInitials,avatarHue,memberMatcher,trimUnicodeWhitespace,projectMemberLabels}=u;
 let state={members:people,now:1800000000},roster=new Map(people.map(p=>[p.id,p])),reportsByManager=new Map(),rosterLabels;
 let filter='',onlyWorking=false,rosterMode='people',directoryRendered=null;const branchChoices=new Map(),personDirectoryVersions=new WeakMap();
 const teamEnabled=false,hasRail=()=>false,owner=()=>false,operatingRoster=()=>false,board={cancel(){}},finder=$('find').closest('label'),results=$('directory-count').parentElement;
 const paintPortrait=(face,portrait)=>{if(portrait)throw Error('No portrait data');return face;},inspect=forbidden,chat={focusComposer:forbidden},openTeamTask=forbidden,assignmentStage=forbidden;
 const plannedDepartments=()=>[],settleOwnerPeopleLayout=()=>{};
 const labels=()=>{rosterLabels=projectMemberLabels(roster.values()).labels;reportsByManager=new Map();for(const p of roster.values()){if(!reportsByManager.has(p.manager_id))reportsByManager.set(p.manager_id,[]);reportsByManager.get(p.manager_id).push(p)}};
 ${declarations}
 labels();directory();
 $('find').oninput=()=>directory();
 return {draw(){labels();directory(true)},rows(){return [...$('people').querySelectorAll('button.person')].map(b=>({id:b.dataset.member,name:b.querySelector('strong').textContent,role:b.querySelector('small').textContent,structure:b.querySelector('.person-structure')?.textContent||'',activity:b.querySelector('.time').textContent}))}};
 `);
  window.fixture=make(u,people,forbidden);
  window.snapshot=fixture.rows();
  const elements=[...document.querySelectorAll('#directory,#directory *')].filter(e=>e instanceof HTMLElement),sizes=elements.map(e=>parseFloat(getComputedStyle(e).fontSize));
  elements.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+'px');
  // New rows inherit enlarged base, and are given their initial matching
  // selector's exact computed authored size by the same scale rule below.
  document.addEventListener('click',e=>{actions.push('click');e.preventDefault()},true);
  return snapshot;
 },{sourceURL,declarations,scale});
 const expected={'child-a':'Reports to Alex · Lead · Coordination · lead-a','child-b':'Reports to Alex · Lead · Coordination · lead-b','child-c':'Reports to Alex · Reviewer · Coordination','child-d':'Reports to Riley'};
 assert.equal(initial.length,9);assert.equal(initial.find(r=>r.id==='lead-a').role,'Lead · Coordination · lead-a');assert.equal(initial.find(r=>r.id==='lead-b').role,'Lead · Coordination · lead-b');assert.equal(initial.find(r=>r.id==='lead-c').role,'Reviewer · Coordination');
 const search=p.locator('#find');await search.focus();await search.press('Control+a');await p.keyboard.insertText('Reader');
 const filtered=await p.evaluate(scale=>{const list=document.getElementById('people');const els=[...list.querySelectorAll('*')].filter(e=>e instanceof HTMLElement);const sizes=els.map(e=>parseFloat(getComputedStyle(e).fontSize));els.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+'px');return fixture.rows()},scale);
 assert.deepEqual(filtered.map(r=>r.id),Object.keys(expected));
 assert.equal(await search.inputValue(),'Reader');assert.equal(await p.locator('#directory-count').textContent(),'4 of 9 members');
 const focus=p.locator('[data-member="child-a"]');await focus.focus();
 const retained=await p.evaluate(()=>{const rows=[...document.querySelectorAll('#people button')],focus=document.activeElement;fixture.draw();return {rows:rows.every((r,i)=>r===document.querySelectorAll('#people button')[i]),focus:document.activeElement===focus}});
 assert.ok(retained.rows&&retained.focus);
 const labels=await p.locator('#people .person-structure').evaluateAll(elements=>elements.map(el=>{const r=el.getBoundingClientRect(),q=new Range();q.selectNodeContents(el);return {text:el.textContent,rect:r.toJSON(),fragments:[...q.getClientRects()].filter(g=>g.width&&g.height).map(g=>g.toJSON()),row:el.closest('button').getBoundingClientRect().toJSON()}}));
 assert.ok(labels.every(l=>l.fragments.length&&l.fragments.every(g=>g.left>=l.row.left-.5&&g.right<=l.row.right+.5)));
 assert.deepEqual(requests,[]);assert.deepEqual(errors,[]);assert.deepEqual(await p.evaluate(()=>actions),[]);
 console.log('MANAGER_CAPTION',JSON.stringify({width,height,scale,dir,forcedColors,initial,filtered,retained,labels}));
 assert.deepEqual(Object.fromEntries(filtered.map(r=>[r.id,r.structure])),expected);
});
