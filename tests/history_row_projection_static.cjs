const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict"),{test}=require("node:test");
const root=path.join(__dirname,"../portal"),source=fs.readFileSync(path.join(root,process.env.STUDIO_HISTORY_SOURCE||"app.js"),"utf8"),ui=fs.readFileSync(path.join(root,"ui.js"),"utf8");
const start=source.indexOf("function drawBriefing(next){"),end=source.indexOf("\n}\nfor(const b of",start);assert.ok(start>=0&&end>start);
const filterStart=source.indexOf("let historyFilterRead;"),filterEnd=source.indexOf("// Only this page's exact Work visit",filterStart);
const filterSource=source.slice(start,end).includes("historyFilterRead")?(assert.ok(filterStart>=0&&filterEnd>filterStart),source.slice(filterStart,filterEnd)):"";
const shared=import("data:text/javascript;base64,"+Buffer.from(ui).toString("base64"));
async function fixture(){
 const {channelDisambiguators,channelTitle,authoredDisplayName,identitySuffixes,line,selectableButton}=await shared;
 let made=0,rows=0,age="Now";const visits=[],handoffs=[],reselected=[],reselectedTitles=[],state={thread:null};
 class El{
  constructor(tag,cls="",value=""){this.tagName=tag;this.className=cls;this.own=String(value??"");this.children=[];this.dataset={};this.parent=null;this.hidden=false;this.scrollTop=0;this.id="";}
  append(...nodes){
   for(const value of nodes){
    const n=typeof value==="string"?new El("#text","",value):value;
    n.parent=this;this.children.push(n);
   }
  }
  prepend(value){this.own=value+this.own;}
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
 const dialog=new El("dialog"),list=new El("div"),body=new El("body"),filterControl=new El("button"),document={body,activeElement:body,getSelection:()=>null};
 const fields={"chat-history":dialog,"conversations":list,"chat-filter":new El("div")};
 fields["chat-filter"].append(filterControl);dialog.append(list,fields["chat-filter"]);
 for(const id of ["stale-filter","archived-filter","chat-back","chat-more","history-close","work-history-title"]){const el=fields[id]=new El("button");el.id=id;dialog.append(el);}
 const $=id=>fields[id];
 const node=(tag,cls,value)=>{made++;if(tag==="div"&&cls==="lineitem")rows++;return new El(tag,cls,value);};
 const build=Function("selectableButton","document","$","node","channelDisambiguators","channelTitle","authoredDisplayName","identitySuffixes","line","elapsed","visit","state","reselected","reselectedTitles",`
   const historyRowMarks=new WeakMap();let historyProjection,briefing=null,view="history",chatPage=1,projectPage=1,maxChats=66,chatKind="",filterRemote=false,revealChats=false,focusHistory=null,returnHistory;
   const historyOpen=()=>true,coordinatorId=()=>"agent",roster=new Map(),threadTitle=row=>row.title,innerHeight=800;
   const conversation=()=>state.thread,switchReason=()=>null,canLeaveChat=()=>true,closeHistory=()=>{},showConversation=visit,chat={focusComposer(){},markPair(thread,identity,title){reselected.push([thread,identity]);reselectedTitles.push(title);}},text=(id,v)=>$(id).textContent=v;
   const captureHistoryFocus=()=>{const dialog=$("chat-history"),focused=document.activeElement,rect=focused.getBoundingClientRect(),bounds=dialog.getBoundingClientRect();return {dialog,focused,rect,bounds,visible:true,restoreHistoryFocus:target=>target?.focus()};};
   ${filterSource}
   ${source.slice(start,end+2)}
   return (threads,explicit=false)=>{if(explicit){briefing=null;revealChats=true;}drawBriefing({items:[],threads,more_threads:false});};`);
 const draw=build(selectableButton,document,$,node,channelDisambiguators,channelTitle,authoredDisplayName,identitySuffixes,line,()=>ageRow(),(row,...args)=>{visits.push(row);handoffs.push(args);},state,reselected,reselectedTitles);
 function ageRow(){return age;}
 filterControl.focus();
 return {draw,list,document,filterControl,visits,handoffs,state,reselected,reselectedTitles,counts:()=>({made,rows}),age:value=>age=value};
}
const heads=()=>Array.from({length:64},(_,i)=>({
 thread:"group:"+(64-i),title:"Fictional conversation "+(64-i),preview:"Fictional preview",
 created_at:2000-i*10,last:9000-i*10,archived:false
}));
test("Passive History sibling change allocates only its changed row",async()=>{
 const f=await fixture(),items=heads();f.draw(items);const old=[...f.list.children],count=f.counts();
 old[30].focus();f.age("Later");items[41]={...items[41],preview:"Changed preview",last:9001};f.draw(items);
 const after=f.counts();console.log("HISTORY_ALLOCATIONS",{rows:after.rows-count.rows,nodes:after.made-count.made});
 assert.equal(after.rows-count.rows,1);assert.equal(after.made-count.made,6); // Includes the isolated channel title.
 assert.equal(f.document.activeElement,old[30]);assert.equal(old[30].lastElementChild.textContent,"Later");
 for(let i=0;i<64;i++)assert.equal(f.list.children[i]===old[i],i!==41);
 f.list.children[41].onclick({detail:0});assert.equal(f.visits[0].preview,"Changed preview");
 old[30].onclick({detail:0});assert.equal(f.visits[1].thread,"group:34");
});
test("Changed focused row, explicit page restore and order retain original replacement semantics",async()=>{
 const f=await fixture(),items=heads().slice(0,3).map(row=>({...row,created_at:2000}));f.draw(items);const old=[...f.list.children];old[0].focus();
 items[0]={...items[0],preview:"Updated exact row",last:9001};f.draw(items);
 assert.notEqual(f.list.children[0],old[0]);assert.notEqual(f.list.children[1],old[1]);assert.equal(f.document.activeElement,f.list.children[0]);
 const second=[...f.list.children];f.filterControl.focus();
 // With equal creation times the newest event brings this group to the front.
 items[1]={...items[1],last:9002};
 f.draw([items[1],items[0],items[2]]);
 assert.notEqual(f.list.children[0],second[0]);assert.notEqual(f.list.children[1],second[1]);assert.equal(f.list.children[2],second[2]);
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
