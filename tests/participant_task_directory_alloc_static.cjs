// Detached ordinary public task directory projection. No app mount, live browser,
// network, real roster, asset fetch, or activation of the stored callbacks.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict'),{test}=require('node:test');
const get=name=>fs.readFileSync(path.resolve(__dirname,'../portal',name),'utf8');
const source=get('participants.js');
function slice(text,a,b){const start=text.indexOf(a),end=text.indexOf(b,start);assert.ok(start>=0&&end>start);return text.slice(start,end);}
const sourceFns=[slice(source,'function button(cls,label,click,glyph){','function control('),slice(source,'function face(name,id,portrait){','function status()'),slice(source,'function uniqueAnchors(rows){','// Keep a native press'),slice(source,'  function memberLabels(','  const workerNames='),slice(source,'  function memberButton(person,names=directoryNames){','  function taskPager('),slice(source,'  function directory(){','  input.oninput='),slice(get('portraits.js'),'export function paintPortrait(','// Describe the portraits').replace('export ', '')].join('\n');
const importPure=text=>import('data:text/javascript;base64,'+Buffer.from(text).toString('base64'));
const modules=Promise.all([importPure(get('ui.js')),importPure(get('portrait-image.js'))]);
let allocations=0;
class Element{
  constructor(tag){this.tag=tag;this.children=[];this.dataset={};this.attrs={};this.text='';const styles={};this.styles=styles;
    this.style={setProperty:(k,v)=>styles[k]=v,removeProperty:k=>delete styles[k]};}
  append(...rows){this.children.push(...rows);}
  prepend(...rows){this.children.unshift(...rows);}
  replaceChildren(...rows){this.text='';this.children=rows;}
  setAttribute(k,v){this.attrs[k]=String(v);}
  removeAttribute(k){delete this.attrs[k];}
  get firstChild(){return this.children[0];}
  set textContent(v){this.children=[];this.text=String(v);}
  get textContent(){return this.text+this.children.map(n=>typeof n==='string'?n:n.textContent).join('');}
  isEqualNode(other){return JSON.stringify(this.shape())===JSON.stringify(other.shape());}
  shape(){return [this.tag,this.className,this.text,this.dataset,this.attrs,this.ariaLabel,this.ariaHidden,this.title,this.dir,this.type,this.styles,this.children.map(n=>typeof n==='string'?n:n.shape())];}
}
async function harness(n){
  const [ui,portrait]=await modules;
  // The production pure module is imported before this inert DOM is installed.
  globalThis.Text=class Text{};globalThis.document={createElement(tag){allocations++;return new Element(tag);}};
  const members=[{id:'w1',name:'Sam worker',role:'Contributor'},{id:'w2',name:'Alex worker',role:'Contributor'}];
  const tasks=Array.from({length:n},(_,i)=>({key:'task:'+i,title:'Review '+(i%2?'Alpha':'Beta')+' '+i,state:'assigned',workers:['w1'],updated_at:1}));
  const overview={name:'Workspace',members,channels:[],tasks},input={value:'review'},list={children:[]},status=new Element('small'),snapshots=[];
  const factory=new Function('ui','portrait','overview','input','list','directoryStatus','observe',`const {memberMatcher,memberDiscoveryText,trimUnicodeWhitespace,memberDisplayName,setMemberName,avatarInitials,avatarHue,node,button:baseButton,line,statusText,identitySuffixes,authoredDisplayName,taskLabel:taskState}=ui; const {portraitStyle}=portrait; const main={id:'none',type:'none'},channelLabels=new Map(),pages=[],owner={id:'owner',name:'Fictional owner'},noListedMembers='No listed members'; let directoryVersion,directoryReader,directoryNames=new Map(),directoryNameFields,taskMarks=new Map();const directoryChannelMarks=new WeakMap(),directoryTaskMarks=new WeakMap(),directoryMemberMarks=new WeakMap(); const workerNames=task=>task.workers.map(id=>directoryNames.get(id)?.label);function myProfile(){}; function replaceDirectory(list,rows){const retained=retainActions(list,rows);observe(rows,retained);list.children=retained;}; ${sourceFns};return ()=>{refreshDirectoryNames();taskMarks=identitySuffixes(overview.tasks.map(({key,title})=>({id:key,title})),r=>r.title,r=>r.id);directory();};`);
  const render=factory(ui,portrait,overview,input,list,status,(rows,retained)=>snapshots.push({proposed:rows.length,reused:rows.filter((row,i)=>row!==retained[i]).length}));
  const draw=()=>{allocations=0;render();return allocations;},key=row=>row.dataset.anchor,taskRows=()=>list.children.filter(row=>key(row)?.startsWith('task:')),
    byId=id=>taskRows().find(row=>key(row)==='task:'+id);
  return {overview,input,list,status,draw,taskRows,byId,snapshots};
}
for(const n of [32,64])test('Normal participant task search narrowing avoids constructing unchanged surviving rows '+n,async()=>{
  const h=await harness(n);assert.equal(h.draw(),4*n+1);const before=new Map(h.taskRows().map(row=>[row.dataset.anchor,row]));
  h.input.value='review alpha';const made=h.draw();
  assert.equal(h.taskRows().length,n/2);assert.ok(h.taskRows().every(row=>before.get(row.dataset.anchor)===row));
  console.log(JSON.stringify({start:n,survivors:n/2,allocated:made,unchangedNodesRetained:h.taskRows().length}));
  h.input.value='review alph';assert.equal(h.draw(),0);assert.equal(h.status.textContent,(n/2)+' matches.');
  assert.equal(made,1,'Only a new section heading is constructed; existing task elements remain attached');
});
test('Participant task directory preserves current displayed title, state, worker label and whole-page exact mark',async()=>{
  const h=await harness(64);h.draw();h.input.value='review alpha';h.draw();
  const old=h.byId('task:1'),sibling=h.byId('task:3');
  h.overview.tasks[1]={...h.overview.tasks[1],title:'Review Alpha revised'};h.draw();
  const renamed=h.byId('task:1');assert.notEqual(renamed,old);assert.match(renamed.textContent,/Alpha revised/);assert.equal(h.byId('task:3'),sibling);
  h.overview.tasks[1]={...h.overview.tasks[1],state:'working'};h.draw();
  const state=h.byId('task:1');assert.notEqual(state,renamed);assert.notEqual(state.children[0].textContent,renamed.children[0].textContent);assert.equal(h.byId('task:3'),sibling);
  h.overview.tasks[1]={...h.overview.tasks[1],workers:['w2']};h.draw();
  const worker=h.byId('task:1');assert.notEqual(worker,state);assert.match(worker.textContent,/Alex worker/);assert.equal(h.byId('task:3'),sibling);
  // A new raw worker array with the same display and a changed sibling still retains that exact button.
  h.overview.tasks[1]={...h.overview.tasks[1],workers:['w2']};h.overview.tasks[3]={...h.overview.tasks[3],title:'Review Alpha changed sibling'};
  const siblingChange=h.draw();assert.equal(h.byId('task:1'),worker);assert.notEqual(h.byId('task:3'),sibling);
  assert.ok(siblingChange>=5);
  // A task hidden by the current state filter may still change a visible title mark.
  h.input.value='working';h.draw();const beforeMark=h.byId('task:1');
  h.overview.tasks[0]={...h.overview.tasks[0],title:h.overview.tasks[1].title};h.draw();
  const marked=h.byId('task:1');assert.notEqual(marked,beforeMark);assert.match(marked.textContent,/task:1/);assert.equal(h.byId('task:0'),undefined);
  h.input.value='review alpha';h.draw();const prior=h.taskRows().slice();h.overview.tasks.reverse();h.draw();assert.deepEqual(h.taskRows(),prior.reverse());
});
test('Participant task directory rejects duplicate current or prior exact task keys',async()=>{
  const h=await harness(32);h.draw();h.input.value='review alpha';h.draw();const old=h.byId('task:1');
  h.overview.tasks.push({...h.overview.tasks.find(t=>t.key==='task:1')});h.draw();
  const dup=h.taskRows().filter(row=>row.dataset.anchor==='task:task:1');assert.equal(dup.length,2);assert.ok(dup.every(row=>row!==old));assert.notEqual(dup[0],dup[1]);
  h.overview.tasks.pop();h.draw();const current=h.byId('task:1');assert.ok(!dup.includes(current));assert.equal(h.taskRows().length,16);
});

test('Changing one displayed task and cloning a surviving worker array allocates only that task',async()=>{
  const h=await harness(64);h.draw();h.input.value='review alpha';h.draw();
  const retained=h.byId('task:1'), changed=h.byId('task:3');
  h.overview.tasks[1]={...h.overview.tasks[1],workers:[...h.overview.tasks[1].workers]};
  h.overview.tasks[3]={...h.overview.tasks[3],title:'Review Alpha changed sibling'};
  const made=h.draw();assert.equal(h.byId('task:1'),retained);assert.notEqual(h.byId('task:3'),changed);
  console.log(JSON.stringify({sameWorkerArrayAndChangedSibling:true,allocated:made}));
  assert.equal(made,5,'One changed task and its section heading are the only new elements');
});
