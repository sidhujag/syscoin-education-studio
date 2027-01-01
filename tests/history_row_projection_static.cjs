const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict"),{test}=require("node:test");
const root=path.join(__dirname,"../portal"),source=fs.readFileSync(path.join(root,process.env.STUDIO_HISTORY_SOURCE||"app.js"),"utf8"),ui=fs.readFileSync(path.join(root,"ui.js"),"utf8");
const start=source.indexOf("function drawBriefing(next){"),end=source.indexOf("\n}\nfor(const b of",start);assert.ok(start>=0&&end>start);
const filterStart=source.indexOf("let historyFilterRead;"),filterEnd=source.indexOf("// Only this page's exact Work visit",filterStart);
const filterSource=source.slice(start,end).includes("historyFilterRead")?(assert.ok(filterStart>=0&&filterEnd>filterStart),source.slice(filterStart,filterEnd)):"";
const guardStart=source.indexOf("function historyReadingGuard(list){");
const guardSource=guardStart<0?"function historyReadingGuard(){}":source.slice(guardStart,start);
const shared=import("data:text/javascript;base64,"+Buffer.from(ui).toString("base64"));
async function fixture(){
 const {channelDisambiguators,channelTitle,authoredDisplayName,identitySuffixes,line,selectableButton}=await shared;
 let made=0,rows=0,age="Now",selectionQueries=0;const visits=[],handoffs=[],reselected=[],reselectedTitles=[],state={thread:null};
 class El{
  constructor(tag,cls="",value=""){this.tagName=tag;this.className=cls;this.own=String(value??"");this.children=[];this.dataset={};this.parent=null;this.hidden=false;this.scrollTop=0;this.id="";}
  append(...nodes){
   for(const value of nodes){
    const n=typeof value==="string"?new El("#text","",value):value;
    n.parent=this;this.children.push(n);
   }
  }
  prepend(value){this.own=value+this.own;}
  insertBefore(n,after){if(n===after)return n;if(n.parent)n.remove();const i=after?this.children.indexOf(after):this.children.length;assert.ok(i>=0);this.children.splice(i,0,n);n.parent=this;return n;}
  closest(tag){return this.tagName===tag?this:this.parent?.closest(tag)||null;}
  get nextElementSibling(){return this.parent?.children[this.parent.children.indexOf(this)+1]||null;}
  get previousElementSibling(){return this.parent?.children[this.parent.children.indexOf(this)-1]||null;}
  get firstChild(){return this.children[0];}
  get lastElementChild(){return this.children.at(-1);}
  get childElementCount(){return this.children.length;}
  get textContent(){return this.own+this.children.map(n=>n.textContent).join("");}
  set textContent(v){this.replaceChildren();this.own=String(v);}
  setAttribute(k,v){this[k]=v;}
  remove(){if(this.parent){if(this.contains(document.activeElement))document.activeElement=document.body;this.parent.children.splice(this.parent.children.indexOf(this),1);this.parent=null;}}
  replaceWith(n){const p=this.parent,i=p.children.indexOf(this);if(this.contains(document.activeElement))document.activeElement=document.body;p.children[i]=n;n.parent=p;this.parent=null;}
  replaceChildren(...nodes){for(const child of [...this.children])child.remove();this.own="";this.append(...nodes);}
  contains(n){return n===this||!!n?.parent&&this.contains(n.parent);}
  get isConnected(){return this===dialog||!!this.parent&&this.parent.isConnected;}
  focus(){document.activeElement=this;}
  scrollIntoView(){}
  getBoundingClientRect(){return {top:0,bottom:40,height:40};}
  querySelector(){return filterControl;}
  querySelectorAll(){return this.children.map(row=>row.lastElementChild).filter(row=>row?.dataset.workConversationAt);}
 }
 const dialog=new El("dialog"),list=new El("div"),body=new El("body"),filterControl=new El("button"),document={body,activeElement:body,hasFocus:()=>true,getSelection:()=>{selectionQueries++;return null;}};
 const fields={"chat-history":dialog,"conversations":list,"chat-filter":new El("div")};
 fields["chat-filter"].append(filterControl);dialog.append(list,fields["chat-filter"]);
 for(const id of ["stale-filter","archived-filter","chat-back","chat-more","history-close","work-history-title"]){const el=fields[id]=new El("button");el.id=id;dialog.append(el);}
 const $=id=>fields[id];
 const node=(tag,cls,value)=>{made++;if(tag==="div"&&cls==="lineitem")rows++;return new El(tag,cls,value);};
 const build=Function("selectableButton","document","$","node","channelDisambiguators","channelTitle","authoredDisplayName","identitySuffixes","line","elapsed","visit","state","reselected","reselectedTitles",`
   const historyRowMarks=new WeakMap();let historyProjection,briefing=null,view="history",chatPage=1,projectPage=1,maxChats=66,chatKind="",filterRemote=false,revealChats=false,focusHistory=null,returnHistory;
   const historyOpen=()=>true,coordinatorId=()=>"agent",roster=new Map(),threadTitle=row=>row.title,innerHeight=800;
   const conversation=()=>state.thread,switchReason=()=>null,canLeaveChat=()=>true,closeHistory=()=>{},showConversation=visit,chat={focusComposer(){},markPrivate(thread,identity,title){reselected.push([thread,identity]);reselectedTitles.push(title);}},text=(id,v)=>$(id).textContent=v;
   const captureHistoryFocus=()=>{const dialog=$("chat-history"),focused=document.activeElement,rect=focused.getBoundingClientRect(),bounds=dialog.getBoundingClientRect();return {dialog,focused,rect,bounds,visible:true,restoreHistoryFocus:target=>target?.focus()};};
   ${filterSource}
   ${guardSource}
   ${source.slice(start,end+2)}
   return (threads,explicit=false)=>{if(explicit){briefing=null;revealChats=true;}drawBriefing({items:[],threads,more_threads:false});};`);
 const draw=build(selectableButton,document,$,node,channelDisambiguators,channelTitle,authoredDisplayName,identitySuffixes,line,()=>ageRow(),(row,...args)=>{visits.push(row);handoffs.push(args);},state,reselected,reselectedTitles);
 function ageRow(){return age;}
 filterControl.focus();
 return {draw,list,document,filterControl,visits,handoffs,state,reselected,reselectedTitles,counts:()=>({made,rows}),age:value=>age=value,selectionQueries:()=>selectionQueries};
}
const heads=()=>Array.from({length:64},(_,i)=>({
 thread:"group:"+(64-i),title:"Fictional conversation "+(64-i),preview:"Fictional preview",
 created_at:2000-i*10,revision:1,unread:0,stale:false,archived:false,concluded:false
}));
test("Passive History sibling change allocates only its changed row",async()=>{
 const f=await fixture(),items=heads();f.draw(items);const old=[...f.list.children],count=f.counts();
 old[30].focus();f.age("Later");items[41]={...items[41],preview:"Changed preview",unread:1};f.draw(items);
 const after=f.counts();console.log("HISTORY_ALLOCATIONS",{rows:after.rows-count.rows,nodes:after.made-count.made});
 assert.equal(after.rows-count.rows,1);assert.equal(after.made-count.made,6); // Includes the isolated channel title.
 assert.equal(f.document.activeElement,old[30]);assert.equal(old[30].lastElementChild.textContent,"Later");
 for(let i=0;i<64;i++)assert.equal(f.list.children[i]===old[i],i!==41);
 f.list.children[41].onclick({detail:0});assert.equal(f.visits[0].preview,"Changed preview");
 old[30].onclick({detail:0});assert.equal(f.visits[1].thread,"group:34");
});
test("Changed focused row, explicit page restore and order retain original replacement semantics",async()=>{
 const f=await fixture(),items=heads().slice(0,3).map(row=>({...row,created_at:2000}));f.draw(items);const old=[...f.list.children];old[0].focus();
 items[0]={...items[0],preview:"Updated exact row",unread:1};f.draw(items);
 assert.notEqual(f.list.children[0],old[0]);assert.notEqual(f.list.children[1],old[1]);assert.equal(f.document.activeElement,f.list.children[0]);
 const second=[...f.list.children];f.filterControl.focus();
 // With equal creation times the newest event brings this group to the front.
 items[1]={...items[1],preview:"Newest ordinary preview",unread:1};
 f.draw([items[1],items[0],items[2]]);
 // Only the changed group gets a fresh row. An exact shifted survivor
 // keeps its original node, while the explicit page path still rebuilds.
 assert.notEqual(f.list.children[0],second[1]);assert.equal(f.list.children[1],second[0]);assert.equal(f.list.children[2],second[2]);
 const third=[...f.list.children];f.draw([items[1],items[0],items[2]],true);
 for(let i=0;i<3;i++)assert.notEqual(f.list.children[i],third[i]);
});

test("History displays the exact channel marker and opens the selected conversation",async()=>{
 const f=await fixture(),rows=heads().slice(0,2).map(row=>({...row,title:"مرحبا!"}));
 rows.push({thread:"pair:a:b",title:"Ana & Lee",created_at:1});
 f.draw(rows);
 for(const [i,identity] of ["Channel #64","Channel #63"].entries()){
  const button=f.list.children[i],caption=button.firstChild.firstChild;
  assert.equal(caption.textContent,"# مرحبا! · "+identity);
  assert.equal(caption.firstChild.tagName,"bdi");
  assert.equal(caption.lastElementChild.dir,"ltr");
  button.onclick({detail:0});assert.deepEqual(f.visits[i],{...rows[i],identity});
 }
 assert.equal(f.list.children[2].firstChild.firstChild.textContent,"↔ Ana & Lee");
});

test("History carries only the exact already visible colliding pair marker",async()=>{
 const f=await fixture(),rows=[{thread:"pair:a:b",title:"Fictional private exchange",created_at:3},
 {thread:"pair:c:b",title:"Fictional private exchange",created_at:2},
 {thread:"pair:d:b",title:"Distinct fictional exchange",created_at:1}];
 f.draw(rows);
 for(let i=0;i<3;i++){
  const button=f.list.children[i],caption=button.firstChild.firstChild;
  const marker=i<2?"Conversation "+rows[i].thread:undefined;
  if(marker)assert.match(caption.textContent,new RegExp(marker));
  else assert.equal(caption.textContent,"↔ "+rows[i].title);
  button.onclick({detail:0}); // Detached fake visit only; no navigation or actual reads.
  assert.equal(f.visits[i],rows[i]);
  assert.equal(f.handoffs[i][2],marker);
 }
});

test("Reselect current History pair reconciles its current visible mark without a new visit",async()=>{
 const f=await fixture(),first={thread:"pair:a:b",title:"Fictional reading",created_at:3},second={thread:"pair:c:b",title:first.title,created_at:2};
 f.draw([first]);f.state.thread=first.thread;f.draw([first,second],true);
 const row=f.list.children[0];assert.match(row.firstChild.firstChild.textContent,/Conversation pair:a:b/);
 row.onclick({detail:0});assert.deepEqual(f.reselected,[[first.thread,"Conversation "+first.thread]]);assert.deepEqual(f.visits,[]);
 f.draw([first],true);f.list.children[0].onclick({detail:0});assert.deepEqual(f.reselected,[[first.thread,"Conversation "+first.thread],[first.thread,undefined]]);assert.deepEqual(f.visits,[]);
});

test("Reselect current exact same-marker pair forwards the current visible bare title",async()=>{
 const f=await fixture(),first={thread:"pair:a:b",title:"Alex & Sam",created_at:3},second={thread:"pair:c:b",title:first.title,created_at:2};
 f.draw([first,second]);f.state.thread=first.thread;
 const renamed={...first,title:"Jo & Sam"},renamedOther={...second,title:renamed.title};
 f.draw([renamed,renamedOther],true);
 assert.equal(f.list.children[0].firstChild.firstChild.textContent,"↔ Jo & Sam · Conversation pair:a:b");
 f.list.children[0].onclick({detail:0});
 assert.deepEqual(f.reselected,[[first.thread,"Conversation "+first.thread]]);
 assert.deepEqual(f.reselectedTitles,[renamed.title]);assert.deepEqual(f.visits,[]);
 f.draw([renamed],true);f.list.children[0].onclick({detail:0});
 assert.deepEqual(f.reselectedTitles,[renamed.title,renamed.title]);assert.deepEqual(f.visits,[]);
});

// Ordinary groups created in one second have equal emitted creation times.
// Nonempty rows then sort by latest event ID descending, which is NOT itself
// included in the History display projection. One newer event in the last
// group changes its preview/unread and moves it ahead of the tied cohort.
const legalHistoryHeads=size=>Array.from({length:size},(_,i)=>({
 thread:"group:"+(size-i),preview:"Ordinary reading "+(size-i),created_at:1800000000,
 title:"Reference group "+(size-i),revision:1,unread:0,stale:false,archived:false,concluded:false
}));
for(const size of [2,18])for(const mode of ["held survivor","filter focus"])test("Pass592 passive History tied group reorder · "+size+" · "+mode,async()=>{
 const f=await fixture(),items=legalHistoryHeads(size);f.draw(items);
 const before=[...f.list.children],heldIndex=Math.floor((size-1)/2),held=before[heldIndex],preview=held.firstChild.lastElementChild;
 const focus=mode==="held survivor"?held:f.filterControl;focus.focus();f.list.parent.scrollTop=180;
 const initial=f.counts();f.draw(items.map(row=>({...row})));
 assert.deepEqual(f.counts(),initial);assert.ok(f.list.children.every((row,i)=>row===before[i]));
 const changed={...items.at(-1),preview:"New ordinary reading",unread:1},next=[changed,...items.slice(0,-1)];
 f.draw(next);const end=f.counts(),same=f.list.children.slice(1).map((row,i)=>row===before[i]);
 const observation={size,mode,rows:end.rows-initial.rows,nodes:end.made-initial.made,retained:same.filter(Boolean).length,
  heldConnected:held.isConnected,previewConnected:preview.isConnected,previewExact:preview===f.list.children[heldIndex+1].firstChild.lastElementChild,
  focusExact:f.document.activeElement===focus,scroll:f.list.parent.scrollTop,visits:f.visits.length};
 console.log("PASS592_HISTORY_REORDER",JSON.stringify(observation));
 assert.deepEqual(f.list.children.map(row=>row.dataset.thread),next.map(row=>row.thread));
 assert.equal(f.list.children[0].firstChild.lastElementChild.textContent,changed.preview);
 assert.notEqual(f.list.children[0],before.at(-1));assert.equal(f.visits.length,0);
 assert.equal(observation.rows,1);assert.equal(observation.nodes,6);assert.ok(same.every(Boolean));
 assert.ok(observation.heldConnected&&observation.previewConnected&&observation.previewExact&&observation.focusExact);
 assert.equal(observation.scroll,180);
});


// Model exact native ordered Text contributions and endpoint retargeting.
// This is not a mounted selection claim; the actual Range regression lives
// in cloud_portal.cjs and uses the same accepted passive display projection.
function readingFixture(backward){
 const text=data=>({data,length:data.length}),row=data=>{const n=text(data);return {n,contains:x=>x===n};};
 const a=row("First"),b=row("Middle"),c=row("Last"),other=row("Other"),outside=text("Outside"),body={},list={children:[a,b,c,other],contains(n){return n===this||this.children.some(row=>row===n||row.contains(n));}};
 const owner={contains:n=>n===owner||list.contains(n)};list.closest=()=>owner;
 const order=()=>list.children.map(row=>row.n);
 const makeRange=(start=null,from=0,end=null,to=0)=>({startContainer:start,startOffset:from,endContainer:end,endOffset:to,
  get collapsed(){return this.startContainer===this.endContainer&&this.startOffset===this.endOffset||order().indexOf(this.startContainer)>order().indexOf(this.endContainer);},
  setStart(n,o){this.startContainer=n;this.startOffset=o;},setEnd(n,o){this.endContainer=n;this.endOffset=o;},
  intersectsNode(n){const nodes=order(),i=nodes.indexOf(n),first=nodes.indexOf(this.startContainer),last=nodes.indexOf(this.endContainer);return first>=0&&last>=first&&i>=first&&i<=last;}});
 let selected=[a.n,b.n,c.n],copy="irstMiddleLas",anchor=backward?c.n:a.n,focus=backward?a.n:c.n,aOffset=backward?3:1,fOffset=backward?1:3;
 const selection={rangeCount:1,isCollapsed:false,clears:0,restores:0,get anchorNode(){return anchor},get focusNode(){return focus},get anchorOffset(){return aOffset},get focusOffset(){return fOffset},
  getRangeAt(){return {startContainer:backward?focus:anchor,startOffset:backward?fOffset:aOffset,endContainer:backward?anchor:focus,endOffset:backward?aOffset:fOffset,intersectsNode:n=>selected.includes(n)};},
  toString(){return copy},removeAllRanges(){this.clears++;this.rangeCount=0;this.isCollapsed=true;copy="";},
  setBaseAndExtent(a,ao,f,fo){this.restores++;anchor=a;focus=f;aOffset=ao;fOffset=fo;const r=makeRange(backward?f:a,backward?fo:ao,backward?a:f,backward?ao:fo);selected=order().filter(n=>r.intersectsNode(n));copy=selected.map(n=>n.data.slice(n===r.startContainer?r.startOffset:0,n===r.endContainer?r.endOffset:n.length)).join("");this.isCollapsed=r.collapsed;this.rangeCount=1;}};
 const document={body,activeElement:owner,hasFocus:()=>true,getSelection:()=>selection,createRange:()=>makeRange(),createTreeWalker(){const nodes=list.children.map(r=>r.n);let i=0;return {nextNode:()=>nodes[i++]||null};}};
 const capture=Function("document","NodeFilter",guardSource+";return historyReadingGuard;")(document,{SHOW_TEXT:4});
 return {a,b,c,other,outside,list,selection,capture,replaceMiddle(same){const fresh=row(same?"Middle":"New");list.children[1]=fresh;selected=[a.n,fresh.n,c.n];copy=same?copy:"irstNewLas";},
  reorder(){list.children=[a,c,b,other];selected=[a.n,c.n];copy="irstLas";},shift(){list.children=[other,a,b,c];},
  changedEndpoint(){list.children=[b,c,other];selected=[b.n,c.n];if(backward){focus=list;fOffset=0;}else{anchor=list;aOffset=0;}copy="MiddleLas";},
  outsideRange(){anchor=outside;focus=outside;aOffset=0;fOffset=3;selected=[];copy="Out";},newerInside(){anchor=other.n;focus=other.n;aOffset=0;fOffset=3;selected=[other.n];copy="Oth";},
  collapse(nonempty){anchor=focus=other.n;aOffset=fOffset=0;selected=[];copy=nonempty?"Other":"";selection.isCollapsed=true;},
  bodyFocus(){document.activeElement=body;},returnOriginal(){list.children=[a,b,c,other];}};
}
for(const backward of [false,true])for(const mode of ["interior changed","same words new interior","interior moved","changed endpoint","unchanged shift","outside","newer outside","newer inside"])
test("Pass592 History selected contribution guard · "+backward+" · "+mode,()=>{
 const f=readingFixture(backward);if(mode==="outside")f.outsideRange();const settle=f.capture(f.list);
 if(mode==="interior changed")f.replaceMiddle(false);else if(mode==="same words new interior")f.replaceMiddle(true);else if(mode==="interior moved")f.reorder();
 else if(mode==="changed endpoint")f.changedEndpoint();else if(mode==="unchanged shift")f.shift();else if(mode==="newer outside")f.outsideRange();else if(mode==="newer inside")f.newerInside();
 settle?.();const retire=["interior changed","same words new interior","interior moved","changed endpoint"].includes(mode);
 assert.equal(f.selection.clears,Number(retire));assert.equal(f.selection.isCollapsed,retire);
});


test("History equal projection samples selection only before its first changed age write",async()=>{
 const f=await fixture(),items=heads().slice(0,3);f.draw(items);const before=f.counts(),rows=[...f.list.children],queries=f.selectionQueries();
 f.draw(structuredClone(items));assert.equal(f.selectionQueries(),queries);assert.deepEqual(f.counts(),before);
 f.age("Later");f.draw(structuredClone(items));assert.equal(f.selectionQueries()-queries,1);assert.deepEqual(f.counts(),before);
 assert.deepEqual(f.list.children,rows);assert.ok(rows.every(row=>row.lastElementChild.textContent==="Later"));
 f.draw(structuredClone(items));assert.equal(f.selectionQueries()-queries,1);assert.deepEqual(f.counts(),before);
});


for(const backward of [false,true])for(const mode of ["exact collapsed after move","exact collapsed nonempty","invalid collapsed nonempty","invalid then exact return","body focus repair"])test("History exact native passage reconstruction · "+backward+" · "+mode,()=>{
 const f=readingFixture(backward),s=f.selection,before=[s.anchorNode,s.anchorOffset,s.focusNode,s.focusOffset,s.toString()],settle=f.capture(f.list);
 if(mode==="invalid collapsed nonempty"||mode==="invalid then exact return")f.replaceMiddle(false);else f.shift();
 if(mode!=="invalid then exact return")f.collapse(mode.includes("nonempty"));if(mode==="body focus repair")f.bodyFocus();settle?.();
 if(mode.startsWith("invalid")){assert.equal(s.toString(),"");assert.equal(s.clears,1);if(mode==="invalid then exact return"){f.returnOriginal();const second=f.capture(f.list);second?.();assert.equal(s.toString(),"");assert.equal(s.restores,0);}}
 else{assert.deepEqual([s.anchorNode,s.anchorOffset,s.focusNode,s.focusOffset,s.toString()],before);assert.equal(s.isCollapsed,false);assert.equal(s.restores,1);}
});

test("History carries the visible retired direct marker and retires it on same-reader reselect",async()=>{
 const f=await fixture(),first={thread:"dm:former-one",title:"Ada",created_at:3},second={thread:"dm:former-two",title:"Ada",created_at:2};
 f.draw([first,second]);
 assert.equal(f.list.children[0].firstChild.firstChild.textContent,"Ada · Conversation "+first.thread);
 f.list.children[0].onclick({detail:0});assert.deepEqual(f.visits,[{...first,identity:"Conversation "+first.thread}]);
 f.state.thread=first.thread;f.list.children[0].onclick({detail:0});
 assert.deepEqual(f.reselected,[[first.thread,"Conversation "+first.thread]]);
 f.draw([first],true);f.list.children[0].onclick({detail:0});
 assert.deepEqual(f.reselected,[[first.thread,"Conversation "+first.thread],[first.thread,undefined]]);
});
