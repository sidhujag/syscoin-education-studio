// Exact source display projection only; no navigation, requests, media or action callbacks.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict"),{test}=require("node:test");
const source=fs.readFileSync(path.join(__dirname,"../portal/chat.js"),"utf8");
const begin=source.slice(source.indexOf("  function begin({title,sub,"),source.indexOf("  function closePickers()",source.indexOf("  function begin({title,sub,")));
const presence=source.slice(source.indexOf("  function presence(roster,"),source.indexOf("\n  return {reset,begin",source.indexOf("  function presence(roster,")));
const initializer=begin.match(/    active=\{[^\n]+\};/)[0];
const beginProjection=begin.slice(begin.indexOf("    if(group)markChannel"),begin.indexOf("    paintPortrait",begin.indexOf("    if(group)markChannel")));
const detail=presence.match(/^    const detail=.*$/m)[0],marker=presence.slice(presence.indexOf("    if(!active.group)identifyContact"),presence.indexOf("    $(\"sector\").classList"));
const project=Function("thread","pairMarker","identity","groupId","p","memberLabels",`
 let active,value="";const title="Fictional exchange",owner=true,person=false,independent=false,channel=false,group=groupId!=null;
 const identifyContact=v=>value=v,markChannel=(title,id)=>value=id,memberIdentity=(p,label)=>label;
 `+initializer+beginProjection+`
 const initial=value;
 `+detail+marker+`
 return {initial,redrawn:value};`);
test("Known exact paired marker remains through passive header redraw",()=>{
 const thread="pair:dev-1:eng",identity="Conversation "+thread,marker={thread,identity};
 assert.deepEqual(project(thread,marker,"",null,null,new Map()),{initial:identity,redrawn:identity});
 const other="pair:dev-2:eng",next={thread:other,identity:"Conversation "+other};
 assert.deepEqual(project(other,next,"",null,null,new Map()),{initial:next.identity,redrawn:next.identity});
});
test("Unique pair and unrelated direct/group retain ordinary identity semantics",()=>{
 assert.deepEqual(project("pair:unique:eng",null,"",null,null,new Map()),{initial:"",redrawn:""});
 assert.deepEqual(project("",null,"",null,{id:"member"},new Map([["member","Member #1"]])),{initial:"",redrawn:"Member #1"});
 assert.deepEqual(project("group:7",null,"Channel #7","7",null,new Map()),{initial:"Channel #7",redrawn:"Channel #7"});
 assert.equal(project("pair:new:eng",{thread:"pair:old:eng",identity:"Conversation pair:old:eng"},"",null,null,new Map()).redrawn,"");
});

test("Current pair marker is updated or retired in place, and cannot transfer to another reader",()=>{
 const start=source.indexOf("  function markPair("),end=source.indexOf("  function channelIdentity(",start);
 // Baseline lacks the display-only entry point; a no-op models its prior same-reader closure.
 const mark=start<0?"function markPair(){}":source.slice(start,end);
 const model=Function("thread",`let active={pairMarker:{thread,identity:""}},writes=[];
 const identifyContact=label=>writes.push(label);
 `+mark+`return {markPair,writes,current:()=>active.pairMarker,reset:()=>active=null};`);
 const thread="pair:a:b",m=model(thread),identity="Conversation "+thread;
 m.markPair("pair:other:b","Conversation pair:other:b");assert.deepEqual(m.writes,[]);
 m.markPair(thread,identity);const current=m.current();assert.deepEqual(current,{thread,identity});assert.deepEqual(m.writes,[identity]);
 m.markPair(thread,identity);assert.equal(m.current(),current);assert.deepEqual(m.writes,[identity]);
 m.markPair(thread);assert.deepEqual(m.current(),{thread,identity:""});assert.deepEqual(m.writes,[identity,""]);
 m.reset();m.markPair(thread,identity);assert.deepEqual(m.writes,[identity,""]);
});
