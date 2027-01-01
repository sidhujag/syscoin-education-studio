// Detached native choice display. Fictional fields only; no app/requests/submission.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {before,after,test}=require('node:test'),{chromium,webkit}=require('playwright-core');
const read=name=>fs.readFileSync(path.join(__dirname,'../portal',name),'utf8');
const src=read('apps.js'),ui=read('ui.js'),css=['style.css','apps-shell.css','apps.css'].map(read).join('\n');
const slice=(a,b)=>{const i=src.indexOf(a),j=src.indexOf(b,i);assert.ok(i>=0&&j>i,[a,b]);return src.slice(i,j);};
const uiURL='data:text/javascript;base64,'+Buffer.from(ui).toString('base64');
const node=ui.match(/export function node\(tag, cls, value\) \{[\s\S]*?\n}/)?.[0].replace(/^export /,'');
const exact=src.match(/^const exact=.*;$/m)?.[0],display=src.match(/^const display=.*;$/m)?.[0];
assert.ok(node&&exact&&display);
// Extract only draft restoration; this detached fixture builds its own label.
const draft=slice('    const initial=input.value;','    wrap.append(input);');
const code=[node,exact,display,slice('const referenceApplicators=','function selectedTarget('),`
 let draft=new Map(),entry,current;
 window.draw=(spec,retain=false)=>{
  current=spec;if(!retain)draft.clear();
  const {schema,native=false,required=true,textBytes=0,scale=1}=spec;
  const data=spec.raw?{type:'integer',enum:[JSON.rawJSON('9007199254740992'),JSON.rawJSON('9007199254740993'),7],default:JSON.rawJSON('9007199254740992')}:schema;
  entry=field(data,required,native,textBytes);
  const key='fiction',wrap=node('label','ap-field','Reporting bundle'),input=entry.input;
  input.required=required;input.ariaLabel='Reporting bundle';input.dataset.returnKey='field:fiction';
  ${draft}
  wrap.append(input);if(entry.exactChoice)wrap.append(entry.exactChoice);
  document.getElementById('fields').replaceChildren(wrap);
  const els=[wrap,...wrap.querySelectorAll('*')],sizes=els.map(e=>parseFloat(getComputedStyle(e).fontSize));
  if(scale!==1)els.forEach((e,i)=>e.style.setProperty('font-size',sizes[i]*scale+'px','important'));
 };
 window.reopen=()=>draw(current,true);
 window.state=()=>{const s=entry.input,v=entry.value();return {index:s.value,selectedIndex:s.selectedIndex,label:s.selectedOptions[0].label,value:exact(v)?{raw:v.rawJSON}:v,draft:draft.get('fiction')};};
 `].join('\n');
const useWebKit=process.env.STUDIO_STATIC_WEBKIT==='1';let browser;
before(async()=>browser=await(useWebKit?webkit:chromium).launch(useWebKit?{}:{executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
async function setup(t,width,height,dir){
 const p=await browser.newPage({viewport:{width,height},offline:true,reducedMotion:'reduce',serviceWorkers:'block'}),requests=[];
 await p.route('**/*',r=>{requests.push(r.request().url());return r.abort();});
 t.after(async()=>{await p.close();assert.deepEqual(requests,[]);});
 await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><main style="height:100dvh"><div class="ap-panel"><header class="ap-top">Fictional form</header><div></div><div class="ap-scroll"><div class="ap-content"><div class="ap-form" id="fields"></div></div></div></div></main></html>');
 await p.evaluate(async ({uiURL,code})=>{
  const ui=await import(uiURL);
  const names=['line','visibleName','identitySuffixes','memberDisplayName','decimalKey'];
  Function(...names,code)(...names.map(name=>ui[name]));
 },{uiURL,code});return p;
}
async function settle(p){await p.evaluate(()=>document.fonts.ready.then(()=>new Promise(ok=>requestAnimationFrame(()=>requestAnimationFrame(ok)))));}
async function context(p,expected){
 const mirror=p.locator('.ap-exact-choice');
 if(expected===null){if(await mirror.count()){assert.ok(!await mirror.isVisible());assert.equal(await mirror.textContent(),'');}return;}
 assert.equal(await mirror.count(),1);assert.equal(await mirror.textContent(),expected);assert.ok(await mirror.isVisible());assert.equal(await mirror.getAttribute('aria-hidden'),'true');
 const geo=await mirror.evaluate(e=>{const port=e.closest('.ap-scroll'),n=e.firstChild,r=new Range(),miss=[];let count=0;
  for(let i=0;i<n.length;i++){if(!n.data[i].trim())continue;count++;r.setStart(n,i);r.setEnd(n,i+1);let q=r.getBoundingClientRect(),b=port.getBoundingClientRect();port.scrollTop+=q.y+q.height/2-(b.y+port.clientTop+port.clientHeight/2);q=r.getBoundingClientRect();b=port.getBoundingClientRect();const c=e.getBoundingClientRect(),l=b.left+port.clientLeft,t=b.top+port.clientTop,x=q.x+q.width/2,y=q.y+q.height/2;
   if(!(q.width>0&&q.height>0&&q.left>=c.left-.6&&q.right<=c.right+.6&&q.left>=l-.6&&q.right<=l+port.clientWidth+.6&&q.top>=t-.6&&q.bottom<=t+port.clientHeight+.6&&x>=0&&x<innerWidth&&y>=0&&y<innerHeight&&e.contains(document.elementFromPoint(x,y))))miss.push({i,char:n.data[i],q:q.toJSON()});}
  return {count,miss,port:port.scrollWidth-port.clientWidth,own:e.scrollWidth-e.clientWidth,doc:document.documentElement.scrollWidth-innerWidth};});
 assert.ok(geo.count>0&&!geo.miss.length&&geo.port<=1&&geo.own<=1&&geo.doc<=1,JSON.stringify(geo));
}
const labels=['Monthly reporting bundle · Northern region','Monthly reporting bundle · Southern region'];
for(const dir of ['ltr','rtl'])test('Native choices with the same visible label keep distinct values and drafts · '+dir,async t=>{
 const p=await setup(t,320,640,dir),sel=p.locator('select');
 for(const named of [false,true]){
  const titles=['East Bay','East  Bay','East\u200b Bay','East Bay · Option 1','Choose…','West'];
  const values=named?titles.map((_,i)=>'region-'+i):titles;
  const schema=named?{oneOf:titles.map((title,i)=>({title,const:values[i]}))}:{type:'string',enum:values};
  await p.evaluate(spec=>draw(spec),{schema,native:named});
  const options=await sel.evaluate(e=>Array.from(e.options,o=>o.label.replace(/\u200b/g,'').replace(/\s+/g,' ').trim()));
  assert.equal(new Set(options).size,titles.length+1);
  assert.equal(options.at(-1),'West');
  const seen=new Set();
  for(let i=0;i<values.length;i++){
   await sel.selectOption(String(i));await p.evaluate(()=>reopen());
   const s=await p.evaluate(()=>state());
   assert.equal(s.value,values[i]);assert.equal(s.index,String(i));
   const visible=await p.locator('.ap-exact-choice').innerText();
   assert.ok(visible.includes(options[i+1])||visible.includes(s.label));
   seen.add(visible.replace(/\u200b/g,'').replace(/\s+/g,' '));
  }
  assert.equal(seen.size,values.length);
 }
});
const geometry=[...[320,1180].flatMap(w=>[1,2,3].flatMap(s=>['ltr','rtl'].map(d=>[w,640,s,d]))),[320,240,3,'ltr'],[320,240,3,'rtl']];
for(const [width,height,scale,dir] of geometry)test('Native string choice remains fully readable '+[width,height,scale,dir].join(' '),async t=>{
 const p=await setup(t,width,height,dir),sel=p.locator('select');
 for(const named of [false,true]){
  const values=named?['north','south']:labels,schema=named?{oneOf:labels.map((title,i)=>({const:values[i],title})),default:values[0]}:{type:'string',enum:labels,default:values[0]};
  await p.evaluate(spec=>draw(spec),{schema,native:named,scale});await settle(p);await sel.focus();
  const check=async i=>{const s=await p.evaluate(()=>state());assert.equal(s.index,String(i));assert.equal(s.selectedIndex,i+1);assert.equal(s.label,labels[i]);assert.equal(s.value,values[i]);await context(p,'Selected value: '+labels[i]);};
  assert.deepEqual(await sel.locator('option').evaluateAll(es=>es.map(e=>e.value)),['','0','1']);
  await check(0);const first=await sel.screenshot({scale:'css',caret:'hide'});
  await sel.selectOption('1');await settle(p);await check(1);assert.equal((await p.evaluate(()=>state())).draft,'1');
  await p.evaluate(()=>reopen());await settle(p);await check(1);
  await sel.focus();await sel.selectOption('0');await settle(p);await check(0);assert.equal((await p.evaluate(()=>state())).draft,undefined);
  assert.ok(first.equals(await sel.screenshot({scale:'css',caret:'hide'})),'same native closed choice after rebuild retains exact rendered pixels');
  await sel.selectOption('');await settle(p);assert.equal((await p.evaluate(()=>state())).index,'');assert.equal((await p.evaluate(()=>state())).value,undefined);await context(p,null);
 }
});
test('Short, mixed and named choice controls retain exact labels and clear context for ordinary scalar/default',async t=>{
 const p=await setup(t,320,640,'ltr'),sel=p.locator('select');
 await p.evaluate(()=>draw({schema:{enum:['Test','Release',7,false,null],default:'Test'},required:false}));
 for(const [i,value,visible] of [['0','Test','Selected value: Test'],['1','Release','Selected value: Release'],['2',7,null],['3',false,null],['4',null,null],['',undefined,null]]){
  await sel.selectOption(i);await settle(p);const s=await p.evaluate(()=>state());assert.equal(s.index,i);assert.equal(s.value,value);await context(p,visible);
 }
 await p.evaluate(()=>draw({schema:{type:'boolean'},native:true,required:false}));await sel.selectOption('1');assert.equal((await p.evaluate(()=>state())).value,false);assert.equal(await p.locator('.ap-exact-choice').count(),0);
 await p.evaluate(()=>draw({schema:{type:'string',enum:['','Ordinary']}}));await sel.selectOption('0');assert.equal((await p.evaluate(()=>state())).value,'');await context(p,'Selected value: ""');
 await p.evaluate(()=>draw({schema:{oneOf:[{const:'north',title:''},{const:'south',title:'Ordinary'}]},native:true}));await sel.selectOption('0');assert.equal((await p.evaluate(()=>state())).value,'north');await context(p,'Selected value: "north"');
 await p.evaluate(()=>draw({schema:{type:'string',enum:['','Ordinary']},textBytes:800}));await sel.selectOption('0');assert.equal((await p.evaluate(()=>state())).value,'');await context(p,'Selected value: Empty text');
 await p.evaluate(()=>draw({schema:{oneOf:[{const:'north',title:'Same'},{const:'south',title:'Same'}]},native:true}));await sel.selectOption('1');assert.equal((await p.evaluate(()=>state())).value,'south');await context(p,'Selected value: "south"');
});
test('Lossless numeric wording and ordinary number/placeholder retirement remain unchanged',async t=>{
 const p=await setup(t,320,640,'ltr'),sel=p.locator('select');
 if(!await p.evaluate(()=>typeof JSON.rawJSON==='function'&&typeof JSON.isRawJSON==='function')){t.skip('Browser lacks native exact JSON numbers');return;}
 await p.evaluate(()=>draw({raw:true,scale:2}));
 for(const [i,value,visible] of [['0',{raw:'9007199254740992'},'Selected exact value: 9007199254740992'],['1',{raw:'9007199254740993'},'Selected exact value: 9007199254740993'],['2',7,null],['',undefined,null]]){
  await sel.selectOption(i);await settle(p);assert.deepEqual((await p.evaluate(()=>state())).value,value);await context(p,visible);
 }
});

test("Shared decimal key preserves large exact spellings without dropping significant digits",async()=>{
 const {decimalKey}=await import(uiURL);
 for(const [raw,canonical] of [["3.000","3"],["3e0","3"],["300e-2","3"],["0.3e1","3"],["-0.00","0"],["-12.000e2","-1200"],["1.00000000000000001","1.00000000000000001"]])
  assert.equal(decimalKey(raw),decimalKey(canonical));
 assert.notEqual(decimalKey("3.00000000000000001"),decimalKey("3"));
 for(const n of [1000,16000,500000]){
  const significant="3"+"0".repeat(n)+"1",raw=significant+"e-"+(n+1);
  assert.equal(Number(raw),3);assert.equal(decimalKey(raw),raw);
  assert.equal(decimalKey("8"+"0".repeat(n)+"e-"+n),decimalKey("8"));
 }
 assert.equal(decimalKey("1e"+"0".repeat(16000)+"0"),decimalKey("1"));
 assert.equal(decimalKey("0e"+"9".repeat(16000)),"0");
 assert.equal(Number("1e"+"9".repeat(16000)),Infinity);
});
