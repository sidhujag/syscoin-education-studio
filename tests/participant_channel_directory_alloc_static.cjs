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
  const members=[{id:"ana",name:"Ana Cruz",role:"Product engineer"},{id:"kai",name:"Kai Lee",role:"Coordinator"}];
  const channels=[{id:1,title:"Release planning",latest:42,revision:2,updated_at:1800000042},{id:2,title:"Design",latest:0,revision:7,updated_at:0},...Array.from({length:38},(_,i)=>({id:i+3,title:"Project "+(i+3),revision:1,latest:0}))];
  channels.sort((a,b)=>b.latest-a.latest||b.id-a.id);
  const overview={name:'Workspace',members,channels,tasks:[]},input={value:'e'},list={children:[]},status=new Element('small'),snapshots=[];
  const factory=new Function('ui','portrait','overview','input','list','directoryStatus','observe',`const {channelPrefix,channelDisambiguators,memberMatcher,memberDiscoveryText,trimUnicodeWhitespace,memberDisplayName,setMemberName,avatarInitials,avatarHue,node,button:baseButton,line,statusText,identitySuffixes,authoredDisplayName,taskLabel:taskState}=ui; const {portraitStyle}=portrait; const main={id:1,type:'chat'};let channelLabels=new Map();const pages=[],owner={id:'owner',name:'Fictional owner'}; let directoryVersion,directoryReader,directoryNames=new Map(),directoryNameFields,taskMarks=new Map();const directoryChannelMarks=new WeakMap(),directoryMemberMarks=new WeakMap(),directoryTaskMarks=new WeakMap(),noListedMembers='No listed members'; const workerNames=task=>task.workers.map(id=>directoryNames.get(id)?.label); function myProfile(){}; function replaceDirectory(list,rows){const retained=retainActions(list,rows);observe(rows,retained);list.children=retained;}; ${sourceFns};return {draw(){refreshDirectoryNames();channelLabels=channelDisambiguators(overview.channels);directory();},current(id){main.id=id;}};`);
  const render=factory(ui,portrait,overview,input,list,status,(rows,retained)=>snapshots.push({proposed:rows.length,reused:rows.filter((row,i)=>row!==retained[i]).length}));
  const draw=()=>{allocations=0;render.draw();return allocations;},key=row=>row.dataset.anchor,memberRows=()=>list.children.filter(row=>key(row)?.startsWith('member:')),
    byId=id=>memberRows().find(row=>key(row)==='member:'+id);
  return {overview,input,list,status,draw,memberRows,byId,snapshots,current:render.current};
}

test("Ordinary participant 40-channel search narrowing allocates only current section headings",async()=>{
 const h=await harness(40),channels=()=>h.list.children.filter(r=>r.dataset.anchor?.startsWith("channel:"));
 h.draw();const old=channels(),before=new Map(old.map(r=>[r.dataset.anchor,r]));
 assert.equal(old.length,40);h.input.value="pro";const allocations=h.draw(),narrow=channels();
 assert.equal(narrow.length,38);assert.ok(narrow.every(r=>r===before.get(r.dataset.anchor)));
 assert.equal(h.status.textContent,"39 matches.");assert.equal(h.memberRows().length,1);
 h.input.value="proj";const memberOnly=h.draw();assert.deepEqual(channels(),narrow);assert.equal(h.memberRows().length,0);assert.equal(h.status.textContent,"38 matches.");
 h.input.value="proje";assert.equal(h.draw(),0);assert.deepEqual(channels(),narrow);
 console.log("CHANNEL_NARROW_ALLOCATIONS",JSON.stringify({prior:40,survivors:38,constructed:allocations,memberOnly,retained:38,equal:0}));
 assert.deepEqual([allocations,memberOnly],[2,1]);
});

const visible=h=>h.list.children.filter(r=>r.dataset.anchor?.startsWith("channel:"));
const byId=(h,id)=>visible(h).find(r=>r.dataset.anchor==="channel:"+id);
const setupProjects=async()=>{const h=await harness(40);h.input.value="project";h.draw();return h;};
const channelInfo=(h,id)=>h.overview.channels.find(g=>g.id===id);
const sortChannels=h=>h.overview.channels.sort((a,b)=>b.latest-a.latest||b.id-a.id);
const save=h=>new Map(visible(h).map(r=>[r.dataset.anchor,r]));
function retained(h,old,except=[]){for(const row of visible(h)){if(!except.includes(row.dataset.anchor)&&old.has(row.dataset.anchor))assert.equal(row,old.get(row.dataset.anchor));}}
test("Channel caption change, new arrival, retirement and exact reorder remain affected-only",async()=>{
 const h=await setupProjects(),before=save(h);
 Object.assign(channelInfo(h,3),{title:"Project three",revision:2});
 const renamed=h.draw();assert.notEqual(byId(h,3),before.get("channel:3"));assert.equal(byId(h,3).textContent,"#Project three");retained(h,before,["channel:3"]);
 const after=save(h);h.overview.channels.push({id:41,title:"Project 41",revision:1,latest:0});sortChannels(h);
 const added=h.draw();assert.equal(byId(h,41).textContent,"#Project 41");retained(h,after);
 const withNew=save(h);h.overview.channels=h.overview.channels.filter(g=>g.id!==4);const retired=h.draw();assert.equal(byId(h,4),undefined);retained(h,withNew);
 const priorOrder=visible(h),newHead=byId(h,3),order=[newHead,...priorOrder.filter(r=>r!==newHead)];
 channelInfo(h,3).latest=100;sortChannels(h);const reordered=h.draw();assert.deepEqual(visible(h),order);
 assert.equal(h.draw(),0);
 console.log("CHANNEL_CHANGE_ALLOCS",JSON.stringify({renamed,added,retired,reordered,equal:0}));
 assert.deepEqual([renamed,added,retired,reordered],[4,4,1,1]);
});
test("Exact visible current channel indicator changes only old/new current rows",async()=>{
 const h=await setupProjects(),before=save(h);h.current(3);const first=h.draw();
 assert.equal(byId(h,3).attrs["aria-current"],"page");assert.notEqual(byId(h,3),before.get("channel:3"));retained(h,before,["channel:3"]);
 const after=save(h);h.current(4);const second=h.draw();assert.equal(byId(h,3).attrs["aria-current"],undefined);assert.equal(byId(h,4).attrs["aria-current"],"page");retained(h,after,["channel:3","channel:4"]);
 assert.equal(visible(h).filter(r=>r.attrs["aria-current"]==="page").length,1);assert.equal(h.draw(),0);
 console.log("CHANNEL_CURRENT_ALLOCS",JSON.stringify({first,second}));assert.deepEqual([first,second],[4,7]);
});
test("Current same-name marker changes affect only colliding rows and retire on removal",async()=>{
 const h=await setupProjects(),before=save(h);
 Object.assign(channelInfo(h,4),{title:channelInfo(h,3).title,revision:2});
 const changed=h.draw();assert.match(byId(h,3).textContent,/Channel #3/);assert.match(byId(h,4).textContent,/Channel #4/);assert.notEqual(byId(h,3),before.get("channel:3"));assert.notEqual(byId(h,4),before.get("channel:4"));retained(h,before,["channel:3","channel:4"]);
 const after=save(h);h.overview.channels=h.overview.channels.filter(g=>g.id!==4);const removed=h.draw();assert.equal(byId(h,3).textContent,"#Project 3");retained(h,after,["channel:3"]);assert.equal(h.draw(),0);
 console.log("CHANNEL_COLLISION_ALLOCS",JSON.stringify({changed,removed}));assert.deepEqual([changed,removed],[11,4]);
});
test("Defensive repeated raw channel IDs never inherit a prior unique row",async()=>{
 const h=await setupProjects(),before=save(h),old=byId(h,3);
 // Deliberate malformed local duplicate, not a normal producer shape.
 h.overview.channels.push({...channelInfo(h,3)});h.draw();const dup=visible(h).filter(r=>r.dataset.anchor==="channel:3");
 assert.equal(dup.length,2);assert.ok(dup.every(r=>r!==old));assert.notEqual(dup[0],dup[1]);retained(h,before,["channel:3"]);
 h.overview.channels.pop();h.draw();assert.ok(!dup.includes(byId(h,3)));retained(h,before,["channel:3"]);
});
