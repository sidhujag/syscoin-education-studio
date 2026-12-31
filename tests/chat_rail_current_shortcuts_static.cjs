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
