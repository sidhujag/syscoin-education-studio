const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict"),{test}=require("node:test");
const source=fs.readFileSync(path.join(__dirname,"../portal/inbox.js"),"utf8"),ui=fs.readFileSync(path.join(__dirname,"../portal/ui.js"),"utf8");
const a=source.indexOf("  function render(total){"),b=source.indexOf("  function seen(){",a);assert.ok(a>=0&&b>a);
const helpers=import("data:text/javascript;base64,"+Buffer.from(ui).toString("base64"));
async function fixture(){
 const {channelDisambiguators,channelTitle,authoredDisplayName,identitySuffixes,memberDisplayName,setMemberName,line,statusText}=await helpers;
 const label=source.match(/^function decisionLabel\(title\)\{[\s\S]*?^\}/m)?.[0];assert.ok(label);
 const decisionLabel=Function(label+";return decisionLabel")();
 let made=0,buttons=0,moves=0,selection=null,selectionQueries=0,removedHook=null;const visits=[];
 class El{
  constructor(tag,cls="",value=""){this.tagName=tag;this.className=cls;this.own=value;this.children=[];this.dataset={};this.parent=null;this.style={};this.scrollTop=0;}
  append(...nodes){
   for(const value of nodes){
    const n=typeof value==="string"?new MockText(value):value;
    if(n.parent)n.remove();n.parent=this;this.children.push(n);
   }
  }
  replaceChildren(...nodes){this.textContent="";this.append(...nodes);}
  remove(){if(this.parent){removedHook?.(this,this.parent,this.parent.children.indexOf(this));this.parent.children.splice(this.parent.children.indexOf(this),1);this.parent=null;}}
  replaceWith(n){const p=this.parent;if(n===this)return;if(n.parent)n.remove();const i=p.children.indexOf(this);p.children[i]=n;n.parent=p;this.parent=null;}
  get parentElement(){return this.parent;}
  get firstElementChild(){return this.children.find(n=>n.tagName!=="#text")||null;}
  get nextElementSibling(){return this.parent?.children[this.parent.children.indexOf(this)+1]||null;}
  get previousElementSibling(){return this.parent?.children[this.parent.children.indexOf(this)-1]||null;}
  insertBefore(n,before){if(n===before)return;if(n.parent===this)moves++;if(n.parent)n.remove();const i=before?this.children.indexOf(before):this.children.length;assert.ok(i>=0);this.children.splice(i,0,n);n.parent=this;}
  before(n){this.parent.insertBefore(n,this);}
  after(n){this.parent.insertBefore(n,this.nextElementSibling);}
  get lastElementChild(){return this.children.filter(n=>n.tagName!=="#text").at(-1);}
  get firstChild(){return this.own?(this.ownNode||=new MockText(this.own,this)):this.children[0]||null;}
  get lastChild(){return this.children.at(-1)||this.firstChild;}
  get data(){return this.own;}
  set data(v){assert.equal(this.tagName,"#text");this.own=String(v);}
  get textContent(){return this.own+this.children.map(n=>n.textContent).join("");}
  set textContent(v){for(const n of this.children)n.parent=null;this.children=[];this.own=String(v);this.ownNode=null;}
  setAttribute(key,value){this[key]=value;}
  removeAttribute(key){delete this[key];}
  contains(n){return n===this||!!n?.parent&&this.contains(n.parent);}
  get isConnected(){return !!this.parent||this===list;}
  matches(){return false;}
  focus(){document.activeElement=this;}
  addEventListener(){}
  querySelectorAll(){return this.children;}
  querySelector(selector){
   if(selector===":scope > button:active")return this.children.find(n=>n.tagName==="button"&&n.matches(":active"))||null;
   if(selector===".copy small")return this.children.find(n=>n.className==="copy")?.children.find(n=>n.tagName==="small")||null;
   if(selector===":scope > .count")return this.children.find(n=>n.className==="count")||null;
   if(selector==="bdi")return this.children.find(n=>n.tagName==="bdi")||null;
   throw Error("Unexpected fixture selector: "+selector);
  }
  shape(){return [this.tagName,this.className,this.own,this.dataset,this.title,this.children.map(n=>n.shape())];}
  isEqualNode(other){return JSON.stringify(this.shape())===JSON.stringify(other.shape());}
 }
 // Native statusText updates an existing single text node in place.
 // Represent both an element's own text and appended text as the actual
 // Text type used by the imported renderer, not a stubbed status helper.
 class MockText extends El{
  constructor(value,owner=null){super("#text","",value);this.owner=owner;this.parent=owner;}
  get data(){return this.owner?this.owner.own:this.own;}
  set data(v){if(this.owner)this.owner.own=String(v);else this.own=String(v);}
  get textContent(){return this.data;}
  get nextSibling(){return this.owner?.children[0]||this.parent?.children[this.parent.children.indexOf(this)+1]||null;}
 }
 globalThis.Text=MockText;
 const list=new El("div"),body=new El("body"),dialog=new El("dialog");dialog.open=true;const document={activeElement:body,body,hasFocus:()=>true,getSelection:()=>{selectionQueries++;return selection;}};
 const selectedChildRange=Function("document",ui.slice(ui.indexOf("export function selectedChildRange("),ui.indexOf("// A surviving focused control")).replace("export ","")+"return selectedChildRange;")(document);
 const fields={"inbox-window":new El("small"),"inbox-close":new El("button")},$=id=>fields[id];
 dialog.append(list,fields["inbox-close"]);body.append(dialog);
 const node=(tag,cls,value)=>{made++;if(tag==="button"&&cls==="lineitem")buttons++;return new El(tag,cls,value);};
 const names=new Map(),name=id=>names.get(id)||id;
 const build=Function("list","dialog","document","$","node","channelDisambiguators","channelTitle","authoredDisplayName","identitySuffixes","decisionLabel","memberDisplayName","setMemberName","line","statusText","selectedChildRange","name","jump",`
 let current=[],rendered,offpage=0;
 const readingMarks=new WeakMap(),rowMotion=new WeakSet(),listReader={focused:()=>null};
 const fullyVisible=()=>false,elementPlacement=()=>null,reveal=()=>{},readingMarkers=()=>[],restoreReadingMarker=()=>{};
 const updateCounts=()=>current.filter(row=>row.kind==="decision");
 ${source.slice(a,b)}
 return rows=>{current=rows;render(rows.length);};`);
 const draw=build(list,dialog,document,$,node,channelDisambiguators,channelTitle,authoredDisplayName,identitySuffixes,decisionLabel,memberDisplayName,setMemberName,line,statusText,selectedChildRange,name,row=>visits.push(row));
 return {list,dialog,close:fields["inbox-close"],draw,names,document,visits,counts:()=>({made,buttons}),moves:()=>moves,setSelection:s=>selection=s,selectionQueries:()=>selectionQueries,onRemove:hook=>removedHook=hook};
}
const heads=()=>Array.from({length:64},(_,i)=>({thread:"dm:agent-"+i,id:10000-10*i,kind:"dm",sender:"agent-"+i,count:1}));
test("One changed unread head does not recreate 63 attached equivalent Inbox rows",async()=>{
 const f=await fixture(),rows=heads();f.draw(rows);const before=[...f.list.children],count=f.counts();
 // Keep the new head between the same two neighbors, in server order.
 const next=rows[41].id+1;
 f.document.activeElement=before[39];rows[41]={...rows[41],id:next,count:2};
 assert.ok(rows.every((row,i)=>!i||row.id<rows[i-1].id));f.draw(rows);
 const after=f.counts();console.log("INBOX_ROW_ALLOCATIONS",JSON.stringify({rows:after.buttons-count.buttons,nodes:after.made-count.made}));
 assert.equal(after.buttons-count.buttons,1);assert.equal(after.made-count.made,5);
 assert.notEqual(f.list.children[41],before[41]);for(let i=0;i<64;i++)if(i!==41)assert.equal(f.list.children[i],before[i]);
 assert.equal(f.document.activeElement,before[39]);assert.equal(f.list.children[41].children[1].textContent,"2");
 f.list.children[41].onclick();assert.equal(f.visits[0].id,next);before[39].onclick();assert.equal(f.visits[1],rows[39]);
});
test("Changed exact labels, head, decision identities and order retire native rows",async()=>{
 const f=await fixture(),rows=heads().slice(0,3).map((row,i)=>({...row,id:75-i}));f.draw(rows);let first=f.list.children[0];
 f.names.set(rows[0].sender,"Renamed contact");f.draw(rows);assert.notEqual(f.list.children[0],first);assert.match(f.list.children[0].textContent,/Renamed contact/);
 first=f.list.children[0];rows[0]={thread:"decision:1",id:77,kind:"decision",sender:"agent-0",title:"Fictional question",count:1};f.draw(rows);
 assert.notEqual(f.list.children[0],first);assert.equal(f.list.children[0].dataset.decisionIdentity,JSON.stringify([77,"agent-0"]));
 first=f.list.children[0];rows[1]={thread:"decision:2",id:76,kind:"decision",sender:"agent-0",title:"Fictional question",count:1};f.draw(rows);
 assert.notEqual(f.list.children[0],first);assert.match(f.list.children[0].textContent,/Decision #1/);assert.match(f.list.children[1].textContent,/Decision #2/);
 assert.equal(f.list.children[0].children[0].children[1].textContent,"Decision needed · Fictional question · Decision #1");
 first=f.list.children[0];f.draw([{...rows[1],id:78},rows[0],rows[2]]);assert.notEqual(f.list.children[1],first);assert.equal(f.list.children[0].dataset.thread,"decision:2");
 f.draw([]);assert.match(f.list.children[0].textContent,/caught up/);
});

test("Inbox preserves authored channel punctuation, exact markers and selected destinations",async()=>{
 const f=await fixture(),rows=["مرحبا!","مرحبا!","\u200b"].map((title,i)=>({
  thread:"group:"+(7+i),id:43-i,sender:"eng",count:1,kind:i?"reply":"mention",title
 }));
 f.draw(rows);
 const labels=["Mentioned you in مرحبا! · Channel #7","Replied in مرحبا! · Channel #8","Replied in Channel #9"];
 for(const [i,button] of f.list.children.entries()){
  const subtitle=button.children[0].children[1];
  assert.equal(subtitle.textContent,labels[i]);
  const parts=subtitle.children.filter(n=>n.tagName==="bdi");
  assert.equal(parts.length,i<2?2:1);assert.equal(parts.at(-1).dir,"ltr");
  button.onclick();assert.equal(f.visits[i],rows[i]);
 }
});

function sameHeadRows(){
 return ["former-1","former-2","eng"].map((sender,i)=>({thread:"dm:"+sender,id:22-i,kind:"dm",sender,count:1}));
}
test("Removing another unread head keeps the held exact message and updates its marker and count",async()=>{
 const f=await fixture(),rows=sameHeadRows();f.names.set(rows[0].sender,"Sam");f.names.set(rows[1].sender,"Sam");
 f.draw(rows);const held=f.list.children[1],before=f.counts();f.document.activeElement=held;
 assert.equal(held.querySelector(".copy small").textContent,"Direct message · Message #21");
 f.draw([{...rows[1],count:2},rows[2]]);
 assert.equal(f.list.children[0],held);assert.equal(f.document.activeElement,held);
 assert.equal(f.counts().buttons,before.buttons);assert.equal(held.querySelector(".copy small").textContent,"Direct message");
 assert.equal(held.querySelector(":scope > .count").textContent,"2");
 held.onclick();assert.equal(f.visits[0].thread,rows[1].thread);assert.equal(f.visits[0].id,rows[1].id);
});
test("A resolved sibling name recomputes exact markers without replacing the held message",async()=>{
 const f=await fixture(),rows=sameHeadRows();f.names.set(rows[1].sender,"Sam");
 f.draw(rows);const held=f.list.children[1];f.document.activeElement=held;
 f.names.set(rows[0].sender,"Sam");f.draw(rows);
 assert.equal(f.list.children[1],held);assert.equal(f.document.activeElement,held);
 assert.equal(held.querySelector(".copy small").textContent,"Direct message · Message #21");
 assert.equal(f.list.children[0].querySelector(".copy small").textContent,"Direct message · Message #22");
 held.onclick();assert.equal(f.visits[0].thread,rows[1].thread);assert.equal(f.visits[0].id,rows[1].id);
});
test("Count-only receipt retains the exact marker and held message",async()=>{
 const f=await fixture(),rows=sameHeadRows();f.names.set(rows[0].sender,"Sam");f.names.set(rows[1].sender,"Sam");
 f.draw(rows);const held=f.list.children[1],subtitle=held.querySelector(".copy small"),marker=subtitle.querySelector("bdi");
 f.document.activeElement=held;const before=f.counts();f.draw([rows[0],{...rows[1],count:2},rows[2]]);
 assert.equal(f.list.children[1],held);assert.equal(f.document.activeElement,held);assert.equal(f.counts().buttons,before.buttons);
 assert.equal(subtitle.querySelector("bdi"),marker);assert.equal(marker.textContent,"Message #21");assert.equal(marker.dir,"ltr");
 assert.equal(held.querySelector(":scope > .count").textContent,"2");
 held.onclick();assert.equal(f.visits[0].thread,rows[1].thread);assert.equal(f.visits[0].id,rows[1].id);
});


// Existing lawful ordinary 64-conversation page: one positive latest event
// per distinct group, descending event IDs, immutable group titles. A new
// unread event changes one head and its order; all other exact heads and
// displayed data are unchanged. No actual row activation.
for(const held of [false,true])test("New latest Inbox head builds only its changed row, held="+held,async()=>{
 const f=await fixture(),rows=Array.from({length:64},(_,i)=>({thread:"group:"+(i+1),id:100-i,title:"Group "+(i+1),sender:"eng",count:1,kind:"mention"}));
 f.names.set("eng","Sam");
 f.draw(rows);const initial=f.counts(),old=[...f.list.children],before=new Map(old.map(row=>[row.dataset.thread,row]));
 if(held)old[30].focus();
 const text=old[12].querySelector(".copy small").querySelector("bdi").firstChild,handlers=old.map(row=>row.onclick);
 f.draw(structuredClone(rows));const equal=f.counts();assert.deepEqual(equal,initial);assert.deepEqual(f.list.children,old);
 rows[41]={...rows[41],count:2};f.draw(rows);const badge=f.counts();assert.deepEqual(badge,equal);assert.equal(f.list.children[41],old[41]);assert.equal(f.list.children[41].querySelector(":scope > .count").textContent,"2");
 const newest={...rows.pop(),id:101,count:2};rows.unshift(newest);
 assert.ok(rows.every((r,i)=>i===0||r.id<rows[i-1].id));
 const moves=f.moves();f.draw(rows);const end=f.counts(),retained=f.list.children.filter(row=>before.get(row.dataset.thread)===row).length;
 assert.deepEqual(f.list.children.map(r=>r.dataset.thread),rows.map(r=>r.thread));
 assert.equal(f.list.children[0].querySelector(":scope > .count").textContent,"2");
 assert.equal(f.list.children[0].querySelector(".copy small").textContent,"Mentioned you in Group 64");
 assert.equal(f.document.activeElement,held?old[30]:f.document.body);assert.deepEqual(f.visits,[]);
 console.log("INBOX_NEW_HEAD_REORDER",JSON.stringify({held,initial,equalDelta:{nodes:equal.made-initial.made,rows:equal.buttons-initial.buttons},countOnlyDelta:{nodes:badge.made-equal.made,rows:badge.buttons-equal.buttons},newHeadDelta:{nodes:end.made-badge.made,rows:end.buttons-badge.buttons},retained,moves:f.moves()-moves}));
 assert.equal(end.buttons-badge.buttons,1);assert.equal(end.made-badge.made,6);assert.equal(retained,63);assert.equal(f.moves()-moves,0);
 assert.notEqual(f.list.children[0],old[63]);assert.notEqual(f.list.children[0].onclick,handlers[63]);
 for(let i=0;i<63;i++){assert.equal(f.list.children[i+1],old[i]);assert.equal(f.list.children[i+1].onclick,handlers[i]);}
 // The title Text's owner is the same actual attached modeled node.
 assert.equal(f.list.children[13].querySelector(".copy small").querySelector("bdi").firstChild,text);
 f.draw([]);assert.match(f.list.children[0].textContent,/caught up/);assert.deepEqual(f.visits,[]);
});

test("Retained same-title ordinary group marker and exact focused row survive a new head",async()=>{
 const f=await fixture(),rows=[
  {thread:"group:7",id:100,title:"Review",sender:"eng",count:1,kind:"mention"},
  {thread:"group:25",id:99,title:"Review",sender:"eng",count:1,kind:"mention"},
  {thread:"group:32",id:98,title:"Independent notes",sender:"eng",count:1,kind:"reply"}
 ];
 f.names.set("eng","Sam");f.draw(rows);const old=[...f.list.children],before=f.counts(),marker=old[0].querySelector(".copy small").children.at(-1);old[0].focus();
 assert.equal(marker.textContent,"Channel #7");const text=marker.firstChild;
 const next=[{...rows[1],id:101,count:2},rows[0],rows[2]];const moved=f.moves();f.draw(next);
 assert.equal(f.list.children[1],old[0]);assert.equal(f.list.children[2],old[2]);assert.notEqual(f.list.children[0],old[1]);assert.equal(f.document.activeElement,old[0]);
 assert.equal(f.list.children[1].querySelector(".copy small").children.at(-1),marker);assert.equal(marker.firstChild,text);
 assert.equal(f.list.children[1].querySelector(".copy small").textContent,"Mentioned you in Review · Channel #7");
 assert.equal(f.list.children[0].querySelector(".copy small").textContent,"Mentioned you in Review · Channel #25");
 assert.equal(f.counts().buttons-before.buttons,1);assert.equal(f.moves()-moved,0);assert.deepEqual(f.visits,[]);
});

// Same lawful ordinary head sequence reported by the exact-head native reviewer.
// Model only DOM Range retargeting at the list boundary, not a native browser.
function projectedGroups(){return [100,99,98,97].map((id,i)=>({thread:"group:"+(i+1),id,title:"Group "+(i+1),sender:"eng",count:1,kind:"mention"}));}
function projectedTitle(row){return row.querySelector(".copy small").querySelector("bdi").firstChild;}
function modeledSelection(anchor,focus,backward,text){
 const s={anchorNode:backward?focus:anchor,anchorOffset:0,focusNode:backward?anchor:focus,focusOffset:3,rangeCount:1,isCollapsed:false,
   clears:0,text,getRangeAt(){return {startContainer:backward?s.focusNode:s.anchorNode,endContainer:backward?s.anchorNode:s.focusNode};},
   toString(){return s.text;},removeAllRanges(){s.clears++;s.rangeCount=0;s.isCollapsed=true;}};
 return s;
}
for(const backward of [false,true])for(const mode of ["changed endpoint","crossed retained endpoints","unchanged exact range","external range","collapsed","newer external selection"])
test("Passive Inbox selected range "+mode+" backward="+backward,async()=>{
 const f=await fixture(),rows=projectedGroups();f.draw(rows);const old=[...f.list.children],title=old.map(projectedTitle);
 const unchanged=mode==="unchanged exact range",crossed=mode==="crossed retained endpoints";
 const external=mode==="external range",collapsed=mode==="collapsed",newer=mode==="newer external selection";
 const s=modeledSelection(external?f.document.body:title[0],external?f.document.body:title[crossed?3:1],backward,"Original selected text");
 if(collapsed){s.isCollapsed=true;s.text="";}
 f.setSelection(s);const queries=f.selectionQueries();f.draw(structuredClone(rows));assert.equal(f.selectionQueries(),queries,"Equal projection does not query selection");
 const replacement=modeledSelection(f.document.body,f.document.body,false,"Later outside reader");
 f.onRemove((row,parent,i)=>{
   if(newer){f.setSelection(replacement);return;}
   if(external||collapsed||unchanged||crossed)return;
   for(const side of ["anchor","focus"])if(row.contains(s[side+"Node"])){s[side+"Node"]=parent;s[side+"Offset"]=i;s.text="Drifted Group 3 and Group 2";}
 });
 const next=unchanged?[{...rows[3],id:101,count:2},rows[0],rows[1],rows[2]]:
    crossed?[{...rows[1],id:101,count:2},rows[0],rows[2],rows[3]]:
    [{...rows[0],id:102,count:2},{...rows[2],id:101,count:2},rows[1],rows[3]];
 assert.ok(next.every((row,i)=>!i||row.id<next[i-1].id));
 f.draw(next);
 assert.deepEqual(f.list.children.map(row=>row.dataset.thread),next.map(row=>row.thread));
 if(mode==="changed endpoint")assert.equal(s.text,"Drifted Group 3 and Group 2");
 // Crossed retained endpoints intentionally model the same copied literal;
 // changed ordered contributing rows alone must retire the old Range.
 if(crossed){assert.equal(s.text,"Original selected text");assert.ok(title[0].owner&&title[3].owner);assert.ok(f.list.contains(s.anchorNode)&&f.list.contains(s.focusNode));}
 console.log("INBOX_SELECTION_GUARD",JSON.stringify({mode,backward,clears:s.clears,newerClears:replacement.clears}));
 assert.equal(s.clears,mode==="changed endpoint"||crossed?1:0);
 assert.equal(replacement.clears,0);assert.deepEqual(f.visits,[]);
});

// Exact local Inbox selection still belongs to the open dialog on Close.
// Model only the native selected-text contribution and row sequence, not
// browser geometry or any actual action. All head IDs remain newest-first.
for(const backward of [false,true])for(const mode of ["insert between","selected count","unchanged sequence","outside dialog","closed dialog","unrelated caption"])
test("Passive Inbox Close-focus selected range "+mode+" backward="+backward,async()=>{
 const f=await fixture(),rows=projectedGroups().map((r,i)=>({...r,id:[100,98,97,96][i]}));f.draw(rows);
 const old=[...f.list.children],title=old.map(projectedTitle),badge=old[0].querySelector(":scope > .count").firstChild;
 const count=mode==="selected count",unrelated=mode==="unrelated caption",outside=mode==="outside dialog";
 const active=outside?new f.close.constructor("button"):f.close;f.document.activeElement=active;
 const s=modeledSelection(unrelated?f.close:title[0],unrelated?f.close:title[1],backward,"");
 if(count)s.toString=()=>"Group 1 "+String(badge.data)+" Group 2";
 else if(unrelated)s.toString=()=>"Outside list";
 else s.toString=()=>{const children=f.list.children,start=children.indexOf(old[0]),end=children.indexOf(old[1]);return children.slice(start,end+1).map(r=>r.dataset.thread).join(" ");};
 if(mode==="closed dialog")f.dialog.open=false;
 f.setSelection(s);const before=s.toString(),queries=f.selectionQueries();f.draw(structuredClone(rows));assert.equal(f.selectionQueries(),queries);
 const next=count?[{...rows[0],count:2},...rows.slice(1)]:mode==="unchanged sequence"?[{...rows[3],id:101,count:2},rows[0],rows[1],rows[2]]:
    [rows[0],{...rows[2],id:99,count:2},rows[1],rows[3]];
 assert.ok(next.every((r,i)=>!i||r.id<next[i-1].id));f.draw(next);
 assert.deepEqual(f.list.children.map(row=>row.dataset.thread),next.map(row=>row.thread));assert.equal(f.document.activeElement,active);
 const after=s.toString();
 if(count){assert.equal(before,"Group 1 1 Group 2");assert.equal(after,"Group 1 2 Group 2");assert.equal(old[0].querySelector(":scope > .count").firstChild,badge);}
 else if(!unrelated&&mode!=="unchanged sequence"){assert.equal(before,"group:1 group:2");assert.equal(after,"group:1 group:3 group:2");}
 else assert.equal(after,before);
 console.log("INBOX_CLOSE_SELECTION_GUARD",JSON.stringify({mode,backward,before,after,clears:s.clears}));
 assert.equal(s.clears,mode==="insert between"||count?1:0);assert.deepEqual(f.visits,[]);
});

// A browser may report a collapsed Selection yet still expose copied text
// after reconciliation. Model this reported anomaly; a genuinely empty
// collapsed range must never be cleared or recreated.
for(const backward of [false,true])for(const mode of ["collapsed nonempty","collapsed empty","collapsed outside"])
test("Passive Inbox native collapsed anomaly model "+mode+" backward="+backward,async()=>{
 const f=await fixture(),rows=projectedGroups();f.draw(rows);const old=[...f.list.children],title=old.map(projectedTitle);
 f.document.activeElement=f.close;
 const s=modeledSelection(title[0],title[1],backward,"Original selected text");f.setSelection(s);
 f.onRemove((row,parent,i)=>{
   if(row!==old[0])return;
   s.isCollapsed=true;
   s.text=mode==="collapsed empty"?"":"Unexpected other copied text";
   // Actual native collapse can report both endpoints at the same list
   // boundary; unrelated external endpoints remain outside the scope.
   s.anchorNode=s.focusNode=mode==="collapsed outside"?f.document.body:parent;
   s.anchorOffset=s.focusOffset=i;
 });
 f.draw([{...rows[0],id:102,count:2},{...rows[2],id:101,count:2},rows[1],rows[3]]);
 assert.equal(f.document.activeElement,f.close);assert.ok(s.isCollapsed);
 console.log("INBOX_COLLAPSED_COPY_GUARD",JSON.stringify({mode,backward,copy:s.text,clears:s.clears}));
 assert.equal(s.clears,mode==="collapsed nonempty"?1:0);assert.equal(s.rangeCount,mode==="collapsed nonempty"?0:1);assert.deepEqual(f.visits,[]);
});
