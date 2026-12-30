// Detached pure shared search-focus state with fictional controls and tokens.
// Browser-native event dispatch/scrolling is intentionally not exercised.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {test}=require("node:test");
const portal=path.resolve(__dirname,"../portal"),source=fs.readFileSync(path.join(portal,"worklog.js"),"utf8");
const ui=fs.readFileSync(path.join(portal,"ui.js"),"utf8");
const helper=ui.slice(ui.indexOf("export function searchResultFocus("),ui.indexOf("// When a chat control disappears")).replace("export ","");
const local=source.slice(source.indexOf("  const resultFocus=searchResultFocus(taskQuery,"),source.indexOf("  // Keep the one list search field"));
assert.ok(helper.includes("function searchResultFocus")&&local.includes("busy&&currentSearch()&&request"));
class Target{
 constructor(){this.events=new Map();}
 addEventListener(type,fn){if(!this.events.has(type))this.events.set(type,[]);this.events.get(type).push(fn);}
 emit(type,data){for(const fn of this.events.get(type)||[])fn(data);}
}
function detached(embedded=false,inDialog=false){
 const document=new Target(),root=new Target(),dialog=inDialog?new Target():null,taskQuery=new Target();
 let focused=0,ready=false;
 document.activeElement=taskQuery;
 const card={focus(){focused++;document.activeElement=card;}};
 root.querySelector=selector=>{assert.equal(selector,".task-card:enabled");return ready?card:null;};
 const cycle={},factory=Function("document","root","dialog","embedded","taskQuery","request","readiness",
  helper+"\nlet busy=true;const currentSearch=()=>true;\n"+local+"\nreturn {loaded(){busy=false;readiness();resultFocus.loaded(request);}};");
 const controls=factory(document,root,dialog,embedded,taskQuery,cycle,()=>{ready=true;});
 const down=()=>taskQuery.emit("keydown",{key:"ArrowDown",defaultPrevented:false,preventDefault(){this.defaultPrevented=true;}});
 return {document,root,dialog,taskQuery,card,down,controls,focused:()=>focused,reader:embedded?document:dialog||root};
}
test("Pending Down still focuses the first completed result without a newer gesture",()=>{
 for(const [embedded,dialog] of [[true,false],[false,true],[false,false]]){
  const s=detached(embedded,dialog);s.down();s.controls.loaded();assert.equal(s.focused(),1);
 }
});
test("New reader motions cancel a delayed Down without blurring the field",()=>{
 for(const [embedded,dialog] of [[true,false],[false,true],[false,false]])for(const type of ["wheel","touchstart","pointerdown"]){
  const s=detached(embedded,dialog);s.down();s.reader.emit(type,{isTrusted:true});
  assert.equal(s.document.activeElement,s.taskQuery);s.controls.loaded();
  assert.equal(s.focused(),0,JSON.stringify({embedded,dialog,type}));
  assert.equal(s.document.activeElement,s.taskQuery);
 }
});
test("Untrusted events and a fresh explicit Down preserve current intent",()=>{
 for(const [embedded,dialog] of [[true,false],[false,true],[false,false]]){
  const untrusted=detached(embedded,dialog);untrusted.down();untrusted.reader.emit("wheel",{isTrusted:false});
  untrusted.controls.loaded();assert.equal(untrusted.focused(),1);
  const fresh=detached(embedded,dialog);fresh.down();fresh.reader.emit("wheel",{isTrusted:true});fresh.down();
  fresh.controls.loaded();assert.equal(fresh.focused(),1);
 }
});
