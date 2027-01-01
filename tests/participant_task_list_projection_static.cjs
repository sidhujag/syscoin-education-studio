const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict"),{test}=require("node:test");
const root=path.join(__dirname,"../portal"),source=fs.readFileSync(path.join(root,process.env.STUDIO_PARTICIPANT_SOURCE||"participants.js"),"utf8");
const ui=import("data:text/javascript;base64,"+Buffer.from(fs.readFileSync(path.join(root,"ui.js"),"utf8")).toString("base64"));
function extract(name){const a=source.indexOf("  function "+name+"("),b=source.indexOf("\n  }",a);assert.ok(a>=0&&b>a,name);return source.slice(a,b+4);}
async function fixture(){
 const {memberDisplayName,authoredDisplayName,taskLabel,countLabel}=await ui;
 let made=0;const visits=[];
 class El{
   constructor(tag,cls="",value=""){this.tagName=tag;this.className=cls;this.own=String(value??"");this.children=[];this.dataset={};this.parent=null;this.scrollTop=0;this.clientHeight=500;this.clientTop=0;this.classList={add:n=>this.className+=" "+n};}
   append(...nodes){for(let n of nodes){if(typeof n==="string")n=new El("#text","",n);if(n.parent)n.remove();n.parent=this;this.children.push(n);}}
   remove(){if(this.parent){this.parent.children.splice(this.parent.children.indexOf(this),1);this.parent=null;}}
   replaceWith(n){const p=this.parent,i=p.children.indexOf(this);p.children[i]=n;n.parent=p;this.parent=null;}
   replaceChildren(...nodes){for(const n of [...this.children])n.remove();this.own="";this.append(...nodes);}
   get parentElement(){return this.parent;}get firstElementChild(){return this.children[0];}get lastElementChild(){return this.children.at(-1);}get firstChild(){return this.children[0];}get nextSibling(){return this.parent?.children[this.parent.children.indexOf(this)+1]||null;}
   get textContent(){return this.own+this.children.map(n=>n.textContent).join("");}set textContent(v){this.replaceChildren();this.own=String(v);}
   get isConnected(){return this===panel||!!this.parent&&this.parent.isConnected;}
   contains(n){return n===this||!!n?.parent&&this.contains(n.parent);}
   matches(s){return s.split(".").filter(Boolean).every(k=>k===this.tagName||this.className.split(" ").includes(k.split("[")[0]));}
   querySelector(selector){
     const scope=selector.startsWith(":scope > "),s=scope?selector.slice(9):selector;const parts=s.split(/ > | /),match=(el,part)=>part.startsWith(".")?el.className.split(" ").includes(part.slice(1)):part.startsWith("#")?el.id===part.slice(1):el.tagName===part;
     const walk=(el,i,direct)=>{for(const child of el.children){if(match(child,parts[i])){if(i===parts.length-1)return child;const nested=walk(child,i+1,false);if(nested)return nested;}if(!direct){const nested=walk(child,i,false);if(nested)return nested;}}return null;};
     return walk(this,0,scope);
   }
   insertBefore(item,next){if(item.parent)item.remove();const i=next?this.children.indexOf(next):this.children.length;item.parent=this;this.children.splice(i,0,item);}
   getBoundingClientRect(){return {top:0,bottom:40,height:40,width:500};}
   shape(){return [this.tagName,this.className,this.own,this.id,this.dataset,this.dir,this.children.map(n=>n.shape())];}
   isEqualNode(other){return !!other&&JSON.stringify(this.shape())===JSON.stringify(other.shape());}
   focus(){document.activeElement=this;}
 }
 const panel=new El("section"),body=new El("body"),document={body,activeElement:body};
 const node=(tag,cls,value)=>{made++;return new El(tag,cls,value);};
 const button=(cls,label,click)=>{const b=node("button",cls,label);b.onclick=click;return b;};
 const control=(label,click)=>button("ph-control",label,click);
 const make=Function("document","node","button","control","memberDisplayName","authoredDisplayName","taskState","count","visit",`
 let overview={members:[],tasks:[]},pages=[],wanted=[],main={},directoryNames=new Map(),taskMarks=new Map();const directoryTaskMarks=new WeakMap();
 const noListedMembers="No listed members",member=id=>overview.members.find(m=>m.id===id),task=key=>overview.tasks.find(t=>t.key===key),
   workerNames=t=>t.workers.map(id=>directoryNames.get(id)?.label),info=type=>({type}),inspect=entry=>visit(entry),
   showMenu=()=>{},back=()=>{},refresh=()=>{},watchInfoReaders=()=>{},captureTaskAnchor=()=>null,restoreTaskAnchor=()=>{},
   fullyVisible=()=>false,elementPlacement=()=>null,innerHeight=500,restoreRowFocus=el=>el.focus();
 ${["heading","taskTitle","taskRow","taskButton","directoryTaskRows","taskPager","renderInfo"].map(extract).join("\n")}
 const updateRows=${source.match(/^function updateRows\(feed,rows\)\{[\s\S]*?^\}/m)[0]};
 const preserveTaskSelection=${source.match(/^function preserveTaskSelection\(pane,rows\)\{[\s\S]*?^\}/m)?.[0]||"()=>{}"};
 const retainPager=${source.match(/^function retainPager\(pager,next\)\{[\s\S]*?^\}/m)[0]};
 const uniqueAnchors=${source.match(/^function uniqueAnchors\(rows\)\{[\s\S]*?^\}/m)[0]};
 const retainActions=${source.match(/^function retainActions\(container,rows\)\{[\s\S]*?^\}/m)[0]};
 return (el)=>{
   const state={el,type:"tasks"};
   return (value,names,marks,path=[])=>{overview=value;directoryNames=names;taskMarks=marks;pages=path;renderInfo.call(state);};
 }; `);
 const draw=make(document,node,button,control,memberDisplayName,authoredDisplayName,taskLabel,countLabel,entry=>visits.push(entry))(panel);
 return {draw,panel,document,visits,count:()=>made};
}
const tasks=()=>Array.from({length:64},(_,i)=>({key:"task:"+i,title:"Fictional task "+i,state:"assigned",workers:["a"],updated_at:1,links:[]}));
const names=()=>new Map([["a",{label:"Fictional member A"}],["b",{label:"Fictional member B"}]]);
test("Public Tasks skips detached nodes on unrelated member and non-rendered task activity",async()=>{
 const f=await fixture(),value={tasks:tasks(),members:[{id:"a",name:"A"},{id:"b",name:"B",role:"Observer"}]},labels=names(),marks=new Map();
 f.draw(value,labels,marks);const pane=f.panel.children[1],old=[...pane.children],count=f.count();old[30].focus();
 value.members[1]={...value.members[1],role:"Updated observer"};
 value.tasks[7]={...value.tasks[7],updated_at:2,links:[{id:1,thread:"group:1"}]};
 f.draw(value,labels,marks);const extra=f.count()-count;console.log("PUBLIC_TASK_REDRAW_NODES",extra);
 assert.equal(extra,0);assert.equal(f.panel.children[1],pane);assert.equal(f.document.activeElement,old[30]);
 assert.deepEqual(pane.children,old);old[30].onclick({detail:0});assert.equal(f.visits[0].key,"task:30");
});
test("Current task display names, exact marker, status, order and page still update",async()=>{
 const f=await fixture(),value={tasks:tasks().slice(0,3),members:[{id:"a"},{id:"b"}]},labels=names(),marks=new Map();
 f.draw(value,labels,marks);let pane=f.panel.children[1];const before=[...pane.children];
 value.members[0]={...value.members[0],name:"Renamed member"};labels.set("a",{label:"Renamed member"});
 value.tasks[1]={...value.tasks[1],title:value.tasks[0].title};marks.set("task:0","Task #0");marks.set("task:1","Task #1");f.draw(value,labels,marks);
 assert.match(pane.children[1].textContent,/Renamed member/);assert.match(pane.children[1].textContent,/Task #1/);
 assert.notEqual(pane.children[1],before[1]);
 value.tasks[1]={...value.tasks[1],state:"completed"};f.draw(value,labels,marks);
 assert.match(pane.children[1].textContent,/Completed/i);
 value.tasks=[value.tasks[1],value.tasks[0],value.tasks[2]];f.draw(value,labels,marks);assert.equal(pane.children[0].dataset.anchor,"task:task:1");
 value.before=100;f.draw(value,labels,marks);assert.match(f.panel.textContent,/Public tasks · Page 1/);assert.match(f.panel.textContent,/Older tasks/);
});

// Current lawful public page shape from the existing mounted public Tasks
// page fixture: positive keys, numeric descending timestamp tie-break,
// immutable titles, empty workers for open rows.
test("One changed public task caption builds only the affected exact row",async()=>{
 const f=await fixture(),rows=Array.from({length:40},(_,i)=>({key:"peer:"+(41-i),title:"Public outcome "+(41-i),updated:1800000000,state:"open",workers:[],links:[]}));
 Object.assign(rows[0],{state:"working",workers:["ana"],links:[{thread:"group:1",id:40}]});
 const value={tasks:rows,members:[{id:"ana",name:"Ana Cruz"},{id:"kai",name:"Kai Lee"}],before:"1800000000:2"},labels=new Map([["ana",{label:"Ana Cruz"}],["kai",{label:"Kai Lee"}]]),marks=new Map();
 f.draw(value,labels,marks);const pane=f.panel.children[1],old=[...pane.children],initial=f.count();
 assert.equal(old.length,40);assert.match(old[0].textContent,/Ana Cruz/);assert.match(old[1].textContent,/No listed members/);old[30].focus();
 f.draw(structuredClone(value),new Map(labels),new Map(marks));const equal=f.count()-initial;
 assert.equal(equal,0);assert.deepEqual(pane.children,old);assert.equal(f.document.activeElement,old[30]);
 value.members[0]={...value.members[0],name:"Ana Reed"};labels.set("ana",{label:"Ana Reed"});
 f.draw(value,labels,marks);const changed=f.count()-initial;
 assert.equal(f.panel.children[1],pane);assert.equal(f.document.activeElement,old[30]);assert.notEqual(pane.children[0],old[0]);assert.match(pane.children[0].textContent,/Ana Reed/);
 for(let i=1;i<40;i++)assert.equal(pane.children[i],old[i]);
 console.log("PUBLIC_TASK_ONE_FIELD",JSON.stringify({initial,equal,changed,retained:39,focus:old[30].dataset.anchor,changedRow:pane.children[0].dataset.anchor}));
 assert.equal(changed,12,"one four-element task plus unchanged per-pane header/content/pager work");
 const current=[...pane.children],before=f.count();
 // A newly updated existing record legitimately moves ahead of the tie.
 value.tasks[5]={...value.tasks[5],updated:1800000001};value.tasks.unshift(value.tasks.splice(5,1)[0]);
 f.draw(value,labels,marks);assert.equal(f.count()-before,8);assert.equal(pane.children[0],current[5]);assert.equal(f.document.activeElement,old[30]);
 assert.deepEqual(pane.children,[current[5],...current.slice(0,5),...current.slice(6)]);
 // Current submitted state is independent of the unchanged title and member caption.
 const working=value.tasks.find(t=>t.key==="peer:41"),at=value.tasks.indexOf(working),unchanged=[...pane.children],last=f.count();
 value.tasks[at]={...working,state:"submitted"};f.draw(value,labels,marks);assert.equal(f.count()-last,12);
 assert.match(pane.children[at].textContent,/Submitted/);assert.match(pane.children[at].textContent,/Ana Reed/);
 for(let i=0;i<40;i++)assert.equal(pane.children[i]===unchanged[i],i!==at);
 assert.equal(f.document.activeElement,old[30]);
});
test("Exact collision marker changes only affected public rows; empty retirement does not reuse detached rows",async()=>{
 const f=await fixture(),value={tasks:[{key:"peer:3",title:"Review notes",updated:1800000000,state:"open",workers:[],links:[]},{key:"peer:2",title:"Other note",updated:1800000000,state:"open",workers:[],links:[]}],members:[]},labels=new Map(),marks=new Map();
 f.draw(value,labels,marks);const pane=f.panel.children[1],old=[...pane.children],initial=f.count();
 // A separately arriving same-title record has its own lawful exact key.
 value.tasks.unshift({key:"peer:4",title:"Review notes",updated:1800000000,state:"open",workers:[],links:[]});
 marks.set("peer:3","peer:3");marks.set("peer:4","peer:4");f.draw(value,labels,marks);
 assert.match(pane.children[0].textContent,/peer:4/);assert.match(pane.children[1].textContent,/peer:3/);assert.equal(pane.children[2],old[1]);assert.notEqual(pane.children[1],old[0]);
 console.log("PUBLIC_TASK_COLLISION",JSON.stringify({allocated:f.count()-initial,retained:1}));
 assert.equal(f.count()-initial,18,"two six-element marked rows and six unchanged pane/header elements");
 const current=[...pane.children];value.tasks=[];marks.clear();f.draw(value,labels,marks);assert.match(pane.textContent,/No public tasks to show yet/);assert.ok(current.every(r=>!r.isConnected));
 value.tasks=[{key:"peer:3",title:"Review notes",updated:1800000000,state:"open",workers:[],links:[]}];f.draw(value,labels,marks);assert.equal(pane.children.length,1);assert.ok(!current.includes(pane.children[0]));assert.doesNotMatch(pane.children[0].textContent,/peer:3/);
});

// Model exact Text range reconstruction and synchronous native retargeting.
// Mounted cases below the existing native fixture exercise browser behavior.
function passageFixture(backward,activeKind){
 const row=id=>{const n={data:"Public reading "+id};n.length=n.data.length;return {id,n,matches:()=>true,contains:x=>x===n};};
 const rows=[34,33,32,31,30,29].map(row),by=id=>rows.find(r=>r.id===id),body={},search={selectionStart:2,selectionEnd:5,selectionDirection:"backward"},heading={},close={},outside={},outsideText={data:"Outside",length:7};
 const pane={children:[...rows],contains(n){return n===this||this.children.some(r=>r===n||r.contains(n));}},owner={contains:n=>[search,heading,close].includes(n)||pane.contains(n)};pane.parentElement=owner;
 const active=activeKind==="search"?search:activeKind==="heading"?heading:activeKind==="close"?close:activeKind==="external"?outside:by(34);
 const order=()=>pane.children.map(r=>r.n),range=(start,from,end,to)=>({startContainer:start,startOffset:from,endContainer:end,endOffset:to,
  get collapsed(){return this.startContainer===this.endContainer&&this.startOffset===this.endOffset;},
  setStart(n,o){this.startContainer=n;this.startOffset=o;},setEnd(n,o){this.endContainer=n;this.endOffset=o;},
  intersectsNode(n){const list=order(),i=list.indexOf(n),a=list.indexOf(this.startContainer),b=list.indexOf(this.endContainer);return i>=0&&a>=0&&b>=a&&i>=a&&i<=b;}});
 const copyOf=r=>order().filter(n=>r.intersectsNode(n)).map(n=>n.data.slice(n===r.startContainer?r.startOffset:0,n===r.endContainer?r.endOffset:n.length)).join("\n");
 const original=range(by(31).n,0,by(31).n,by(31).n.length);let initial=original;
 const s={rangeCount:1,isCollapsed:false,clears:0,restores:0,range:initial,copy:copyOf(initial),
  getRangeAt(){return this.range;},toString(){return this.copy;},removeAllRanges(){this.clears++;this.rangeCount=0;this.isCollapsed=true;this.copy="";},
  setBaseAndExtent(a,ao,f,fo){this.restores++;this.anchorNode=a;this.anchorOffset=ao;this.focusNode=f;this.focusOffset=fo;const list=order(),reverse=list.indexOf(a)>list.indexOf(f)||a===f&&ao>fo;
   this.range=reverse?range(f,fo,a,ao):range(a,ao,f,fo);this.copy=copyOf(this.range);this.rangeCount=1;this.isCollapsed=this.range.collapsed;}};
 const reset=(a,b)=>{initial=range(a,0,b,b.length);Object.assign(s,{range:initial,copy:copyOf(initial),rangeCount:1,isCollapsed:false,anchorNode:backward?b:a,anchorOffset:backward?b.length:0,focusNode:backward?a:b,focusOffset:backward?0:b.length});};reset(by(31).n,by(31).n);
 const document={activeElement:active,body,hasFocus:()=>true,getSelection:()=>s,createRange:()=>range(null,0,null,0),
  createTreeWalker(item){let once=false;return {nextNode(){if(once)return null;once=true;return item.n;}};}};
 const uiSource=fs.readFileSync(path.join(root,"ui.js"),"utf8"),selectedStart=uiSource.indexOf("export function selectedChildRange("),selectedEnd=uiSource.indexOf("// A surviving focused control",selectedStart);
 const selectionSource=uiSource.slice(selectedStart,selectedEnd).replace("export ",""),guard=source.match(/^function preserveTaskSelection\(pane,rows\)\{[\s\S]*?^\}/m)[0];
 const capture=Function("document","NodeFilter",selectionSource+guard+";return preserveTaskSelection;")(document,{SHOW_TEXT:4});
 return {pane,owner,document,s,by,search,close,heading,outside,outsideText,reset,capture,move(){pane.children=[by(31),...rows.filter(r=>r.id!==31)];},
  corrupt(){s.anchorNode=s.focusNode=by(34).n;s.anchorOffset=s.focusOffset=0;s.isCollapsed=true;s.copy="Public reading 34";s.range=range(by(34).n,0,by(34).n,0);},
  drift(){s.isCollapsed=true;s.copy="Public reading 34";},newerOutside(){s.anchorNode=s.focusNode=outsideText;s.anchorOffset=0;s.focusOffset=7;s.copy="Outside";s.isCollapsed=false;document.activeElement=outside;}};
}
for(const backward of [false,true])for(const mode of ["search focus","heading focus","Close focus","collapsed invalid span","same endpoints wrong copy","external focus","newer outside","unchanged exact"])
test("Public Tasks selected passage local repair · "+backward+" · "+mode,()=>{
 const x=passageFixture(backward,mode==="search focus"?"search":mode==="heading focus"?"heading":mode==="Close focus"?"close":mode==="external focus"?"external":"row");
 if(mode==="collapsed invalid span")x.reset(x.by(31).n,x.by(29).n);const before={anchor:x.s.anchorNode,focus:x.s.focusNode,a:x.s.anchorOffset,f:x.s.focusOffset,copy:x.s.copy,active:x.document.activeElement,caret:[x.search.selectionStart,x.search.selectionEnd,x.search.selectionDirection]};
 const next=[x.by(31),...x.pane.children.filter(r=>r.id!==31)],restore=x.capture(x.pane,next);x.move();
 if(mode==="newer outside")x.newerOutside();else if(mode==="same endpoints wrong copy")x.drift();else if(mode!=="unchanged exact")x.corrupt();restore?.();
 if(mode==="collapsed invalid span")assert.ok(x.s.clears===1&&x.s.copy==="");
 else if(mode==="external focus")assert.ok(x.s.restores===0&&x.s.clears===0);
 else if(mode==="newer outside")assert.ok(x.s.restores===0&&x.s.clears===0&&x.s.copy==="Outside");
 else {assert.deepEqual([x.s.anchorNode,x.s.focusNode,x.s.anchorOffset,x.s.focusOffset,x.s.copy],[before.anchor,before.focus,before.a,before.f,before.copy]);assert.equal(x.s.isCollapsed,false);assert.equal(x.document.activeElement,before.active);assert.deepEqual([x.search.selectionStart,x.search.selectionEnd,x.search.selectionDirection],before.caret);}
 if(mode==="unchanged exact")assert.equal(x.s.restores,0);
});
