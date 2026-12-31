// Inert fictional rail current-state projection only; no application or navigation.
const {test}=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const source=fs.readFileSync(path.join(__dirname,"../portal/chat-nav.js"),"utf8");
const helper=source.indexOf("  function markShortcut("),first=helper>=0?helper:source.indexOf("  function highlight(");
const last=source.indexOf("  const searchStatus=",first);
const branch=source.indexOf('      '+(helper>=0?'markShortcut(inbox,false);':'inbox.classList.remove("current");'));
const end=source.indexOf("tools.board(true);",branch);
assert.ok(first>=0&&last>first&&branch>=0&&end>branch);
const projection=source.slice(first,last)+"\nfunction direct(){"+source.slice(branch,end)+"}\nreturn {highlight,direct};";
function node(thread){
 const attributes=new Map(),classes=new Set();
 return {dataset:{thread},attributes,classes,setAttribute(k,v){attributes.set(k,v);},removeAttribute(k){attributes.delete(k);},
  classList:{toggle(k,v){if(v)classes.add(k);else classes.delete(k);},add(k){classes.add(k);},remove(k){classes.delete(k);}}};
}
test("Rail shortcuts expose the same one current destination as their visual state",()=>{
 const one=node("one"),two=node("two"),tasks=node(),inbox=node(),nodes=[one,two,tasks,inbox];
 let active=null,board=false;const phone={matches:false},rail={querySelectorAll:()=>[one,two]},$=id=>id==="rail-tasks"?tasks:{hasChildNodes:()=>board};
 const {highlight,direct}=Function("rail","$","inbox","thread","phone",projection)(rail,$,inbox,()=>active,phone);
 function check(expected){
  assert.deepEqual(nodes.map((v,i)=>i<2?v.attributes.has("aria-current"):v.classes.has("current")),expected);
  assert.deepEqual(nodes.map(v=>v.attributes.get("aria-current")??null),expected.map(v=>v?"true":null));
 }
 for(const thread of [null,"one","two","missing"])for(const hasBoard of [false,true])for(const mobile of [false,true]){
  active=thread;board=hasBoard;phone.matches=mobile;highlight();
  check([thread==="one",thread==="two",!thread&&hasBoard,!thread&&!hasBoard&&!mobile]);
 }
 // A direct Tasks mark must immediately clear any earlier Inbox current marker.
 for(const hasBoard of [false,true])for(const mobile of [false,true]){
  active=null;board=hasBoard;phone.matches=mobile;highlight();direct();check([false,false,true,false]);
  board=false;highlight();check([false,false,false,!mobile]);
 }
});

// Compose the exact ordinary Knowledge jump, board route and shortcut
// projection using inert fictional readers. No app setup or data requests.
test("Knowledge task handoff marks the visible Tasks shortcut immediately",()=>{
 const work=fs.readFileSync(path.join(__dirname,"../portal/worklog.js"),"utf8");
 const knowledge=fs.readFileSync(path.join(__dirname,"../portal/knowledge.js"),"utf8");
 const part=(src,begin,end)=>{const a=src.indexOf(begin),b=src.indexOf(end,a);assert.ok(a>=0&&b>a);return src.slice(a,b);};
 const showChat=part(source,"  function showChat(){","  const library=knowledge(");
 const taskCallback=part(source,"    task:(key,back)=>","  });");
 const openTask=part(work,"  function openTask(item,back){","  return {\n    dockKnowledge(");
 const jump=part(knowledge,"  function jump(item,feedback,from){","  function cite(");
 for(const mode of ["desktop","refused","thread","phone"]){
  const inbox=node(),tasks=node(),row=node("fictional-thread");
  let title="Inbox",child=false,closed=false,side=false;
  const board={hasChildNodes:()=>child,linking:()=>false,show:()=>{child=true;}};
  const make=Function("inbox","tasks","row","board","mode","setTitle","closeKnowledge","showSide",`
   let showList=true,phone={matches:mode==="phone"},current=()=>true,thread=()=>mode==="thread"?"fictional-thread":null,
    rail={querySelectorAll:()=>[row]},modal={open:true,classList:{contains:()=>false}},
    $=id=>id==="rail-tasks"?tasks:id==="rail-start"?{hidden:false}:board,
    text=(_id,label)=>setTitle(label),busy=()=>mode==="refused",discussion={busy:()=>false,hasDraft:()=>false},
    inside=()=>true,work={linking:()=>false},person="",setPanel=()=>showSide();
   const visible=()=>true,toggleList=value=>{showList=value;highlight();};
   ${part(source,helper>=0?"  function markShortcut(":"  function highlight(","  const searchStatus=")}
   ${showChat}${openTask}
   const tools={openTask},library={${taskCallback}};
   const task=library.task,position=()=>({}),returnFocus=null,restoreFocus=null,close=()=>closeKnowledge();
   ${jump}
   return {highlight,jump};
  `);
  const fixture=make(inbox,tasks,row,board,mode,txt=>{title=txt;},()=>{closed=true;},()=>{side=true;});
  fixture.highlight();
  const current=()=>[row,inbox,tasks].map(n=>n.attributes.get("aria-current")||null);
  const classes=()=>[inbox,tasks].map(n=>n.classes.has("current"));
  const feedback={};fixture.jump({key:"fictional-reference",task_key:"fictional-task"},feedback,null);
  if(mode==="refused"){
   assert.equal(title,"Inbox");assert.equal(child,false);assert.equal(closed,false);assert.ok(feedback.textContent);assert.deepEqual(classes(),[true,false]);assert.deepEqual(current(),[null,"true",null]);
  }else if(mode==="thread"){
   assert.equal(title,"Inbox");assert.equal(child,false);assert.equal(closed,true);assert.equal(side,true);assert.deepEqual(classes(),[false,false]);assert.deepEqual(current(),["true",null,null]);
  }else{
   assert.equal(title,"Tasks");assert.equal(child,true);assert.equal(closed,true);assert.deepEqual(classes(),[false,true]);assert.deepEqual(current(),[null,null,"true"]);
  }
 }
});
