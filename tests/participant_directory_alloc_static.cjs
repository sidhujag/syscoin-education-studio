// Detached ordinary public directory projection. No app mount, live browser,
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
  setAttribute(k,v){this.attrs[k]=String(v);}
  removeAttribute(k){delete this.attrs[k];}
  get firstChild(){return this.children[0];}
  set textContent(v){this.children=[];this.text=String(v);}
  get textContent(){return this.text+this.children.map(n=>n.textContent).join('');}
  isEqualNode(other){return JSON.stringify(this.shape())===JSON.stringify(other.shape());}
  shape(){return [this.tag,this.className,this.text,this.dataset,this.attrs,this.ariaLabel,this.ariaHidden,this.title,this.dir,this.type,this.styles,this.children.map(n=>n.shape())];}
}
async function harness(n){
  const [ui,portrait]=await modules;
  // The production pure module is imported before this inert DOM is installed.
  globalThis.Text=class Text{};globalThis.document={createElement(tag){allocations++;return new Element(tag);}};
  const members=Array.from({length:n},(_,i)=>({id:'m'+i,name:(i%2?'Alpha':'Beta')+' Member '+i,role:'Team contributor'}));
  const overview={name:'Workspace',members,channels:[],tasks:[]},input={value:'team'},list={children:[]},status=new Element('small'),snapshots=[];
  const factory=new Function('ui','portrait','overview','input','list','directoryStatus','observe',`const {memberMatcher,memberDiscoveryText,trimUnicodeWhitespace,memberDisplayName,setMemberName,avatarInitials,avatarHue,node,button:baseButton,line,statusText,identitySuffixes,authoredDisplayName,taskLabel:taskState}=ui; const {portraitStyle}=portrait; const main={id:'none',type:'none'},channelLabels=new Map(),pages=[],owner={id:'owner',name:'Fictional owner'}; let directoryVersion,directoryReader,directoryNames=new Map(),directoryNameFields,taskMarks=new Map();const directoryChannelMarks=new WeakMap(),directoryMemberMarks=new WeakMap(),directoryTaskMarks=new WeakMap(),noListedMembers='No listed members'; const workerNames=task=>task.workers.map(id=>directoryNames.get(id)?.label); function myProfile(){}; function replaceDirectory(list,rows){const retained=retainActions(list,rows);observe(rows,retained);list.children=retained;}; ${sourceFns};return ()=>{refreshDirectoryNames();directory();};`);
  const render=factory(ui,portrait,overview,input,list,status,(rows,retained)=>snapshots.push({proposed:rows.length,reused:rows.filter((row,i)=>row!==retained[i]).length}));
  const draw=()=>{allocations=0;render();return allocations;},key=row=>row.dataset.anchor,memberRows=()=>list.children.filter(row=>key(row)?.startsWith('member:')),
    byId=id=>memberRows().find(row=>key(row)==='member:'+id);
  return {overview,input,list,status,draw,memberRows,byId,snapshots};
}
for(const n of [32,64,128])test('Normal participant search narrowing avoids constructing unchanged surviving rows '+n,async()=>{
    const h=await harness(n);assert.equal(h.draw(),5*n+1);const before=new Map(h.memberRows().map(row=>[row.dataset.anchor,row]));
    h.input.value='team alpha';const made=h.draw();
    assert.equal(h.memberRows().length,n/2);assert.ok(h.memberRows().every(row=>before.get(row.dataset.anchor)===row));
    console.log(JSON.stringify({start:n,survivors:n/2,allocated:made,unchangedNodesRetained:h.memberRows().length}));
    h.input.value='team alph';assert.equal(h.draw(),0,'Equal matched set remains silent and allocates nothing');
    assert.equal(h.status.textContent,(n/2)+' matches.');
    assert.equal(made,1,'Only a new section heading is constructed; existing member elements remain attached');
});
test('Participant directory exact name, role, portrait and whole-roster labels invalidate only the changed row',async()=>{
  const h=await harness(64);h.draw();h.input.value='team alpha';h.draw();
  const before=h.byId('m1'), sibling=h.byId('m3');
  h.overview.members[1]={...h.overview.members[1],name:'Alpha revised'};h.draw();
  const renamed=h.byId('m1');assert.notEqual(renamed,before);assert.equal(h.byId('m3'),sibling);assert.equal(renamed.ariaLabel,'Alpha revised');
  h.overview.members[1]={...h.overview.members[1],role:'Team designer'};h.draw();
  const role=h.byId('m1');assert.notEqual(role,renamed);assert.equal(role.attrs['aria-description'],'Team designer');assert.equal(h.byId('m3'),sibling);
  h.overview.members[1]={...h.overview.members[1],portrait:'p02'};h.draw();
  const portrait=h.byId('m1');assert.notEqual(portrait,role);assert.equal(portrait.children[0].dataset.portrait,'p02');assert.equal(h.byId('m3'),sibling);
  // A filtered-out member with the same name changes the whole-directory identity label.
  h.overview.members[0]={...h.overview.members[0],name:'Alpha revised',role:'Other contributor'};h.draw();
  const collision=h.byId('m1');assert.notEqual(collision,portrait);assert.match(collision.ariaLabel,/m1/);assert.equal(h.byId('m0'),undefined);assert.equal(h.byId('m3'),sibling);
  // Reordering changes only row order, not the exact selected element identity.
  const old=h.memberRows().slice();h.overview.members.reverse();h.draw();assert.deepEqual(h.memberRows(),old.reverse());
});
test('Participant directory rejects ambiguous duplicate old or new member keys',async()=>{
  const h=await harness(32);h.draw();h.input.value='team alpha';h.draw();const old=h.byId('m1');
  h.overview.members.push({...h.overview.members.find(p=>p.id==='m1')});h.draw();
  const dup=h.memberRows().filter(row=>row.dataset.anchor==='member:m1');assert.equal(dup.length,2);assert.ok(dup.every(row=>row!==old));assert.notEqual(dup[0],dup[1]);
  h.overview.members.pop();h.draw();const current=h.byId('m1');assert.ok(!dup.includes(current));assert.equal(h.memberRows().length,16);
});
