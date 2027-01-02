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
const legalHistoryHeads=size=>Array.from({length:size},(_,i)=>({
 thread:"group:"+(size-i),preview:"Ordinary reading "+(size-i),created_at:1800000000,
 title:"Reference group "+(size-i),revision:1,unread:0,stale:false,archived:false,concluded:false
}));
// Lawful History local Show more state: 6 + five 12-row expansions =66
// visible, producer first page up to128. One newer ordinary group event can
// put the old last visible row below the limit without deleting its record.
for(const mode of ["retained reader","retired visible reader"])test("History 66-row current visible cap "+mode,async()=>{
 const f=await fixture(),items=legalHistoryHeads(66);f.draw(items);
 const old=f.list.children.slice(),held=old[mode==="retained reader"?20:65],preview=held.firstChild.lastElementChild;
 held.focus();f.list.parent.scrollTop=180;const before=f.counts(),q0=f.selectionQueries();
 const added={...items[0],thread:"group:67",title:"Reference group 67",preview:"New ordinary reading",unread:1};
 const next=[added,...items];f.draw(next);
 const after=f.counts(),current=f.list.children.slice(),delta={rows:after.rows-before.rows,nodes:after.made-before.made};
 const retained=old.filter(row=>current.includes(row)).length;
 assert.equal(current.length,66);assert.deepEqual(current.map(r=>r.dataset.thread),next.slice(0,66).map(r=>r.thread));
 assert.ok(!old[65].isConnected);
 if(mode==="retained reader"){
   assert.deepEqual(delta,{rows:1,nodes:6});assert.equal(retained,65);assert.equal(f.document.activeElement,held);
   assert.ok(held.isConnected&&preview.isConnected);
 }else{
   assert.deepEqual(delta,{rows:1,nodes:6});assert.equal(retained,65);
   assert.equal(f.document.activeElement,f.filterControl);assert.ok(!preview.isConnected);
 }
 const q1=f.selectionQueries();assert.equal(q1-q0,1);
 const afterReplay=f.counts();f.draw(structuredClone(next));assert.deepEqual(f.counts(),afterReplay);assert.equal(f.selectionQueries(),q1);assert.deepEqual(f.list.children,current);assert.deepEqual(f.visits,[]);
 console.log("HISTORY_VISIBLE_CAP",JSON.stringify({mode,visible:66,accepted:67,delta,retained,exactFocus:mode==="retained reader",fallback:mode!=="retained reader",equal:0}));
});

// The unchanged same-key focused row policy remains separate from the absent key exception.
test("History changed current focused row still rebuilds",async()=>{
 const f=await fixture(),items=legalHistoryHeads(66);f.draw(items);const old=f.list.children.slice(),held=old[20];held.focus();const before=f.counts();
 const next=items.map((r,i)=>i===20?{...r,preview:"Changed ordinary reading",unread:1}:r);f.draw(next);const after=f.counts();
 assert.deepEqual({rows:after.rows-before.rows,nodes:after.made-before.made},{rows:66,nodes:396});assert.equal(old.filter(r=>r.isConnected).length,0);assert.equal(f.document.activeElement.dataset.thread,held.dataset.thread);
});
 test("History absent trailing focused row retains unaffected projection",async()=>{
 const f=await fixture(),items=legalHistoryHeads(66);f.draw(items);const old=f.list.children.slice();old.at(-1).focus();const before=f.counts();f.draw(items.slice(0,-1));assert.deepEqual(f.counts(),before);assert.equal(old.filter(r=>r.isConnected).length,65);assert.equal(f.document.activeElement,f.filterControl);
});
