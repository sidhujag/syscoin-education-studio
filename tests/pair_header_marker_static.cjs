// Exact source display projection only; no navigation, requests, media or action callbacks.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict"),{test}=require("node:test");
const source=fs.readFileSync(path.join(__dirname,"../portal/chat.js"),"utf8");
const begin=source.slice(source.indexOf("  function begin({title,sub,"),source.indexOf("  function closePickers()",source.indexOf("  function begin({title,sub,")));
const presence=source.slice(source.indexOf("  function presence(roster,"),source.indexOf("\n  return {reset,begin",source.indexOf("  function presence(roster,")));
const initializer=begin.match(/    active=\{[^\n]+\};/)[0];
const beginProjection=begin.slice(begin.indexOf("    if(group)markChannel"),begin.indexOf("    paintPortrait",begin.indexOf("    if(group)markChannel")));
const detail=presence.match(/^    const detail=.*$/m)[0],marker=presence.slice(presence.indexOf("    if(!active.group)identifyContact"),presence.indexOf("    $(\"sector\").classList"));
const project=Function("thread","privateMarker","identity","groupId","p","memberLabels",`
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
 const start=source.indexOf("  function markPrivate("),end=source.indexOf("  function channelIdentity(",start);
 // Baseline lacks the display-only entry point; a no-op models its prior same-reader closure.
 const mark=start<0?"function markPrivate(){}":source.slice(start,end);
 const model=Function("thread",`let active={privateMarker:{thread,identity:""}},writes=[];
 const identifyContact=label=>writes.push(label);
 `+mark+`return {markPrivate,writes,current:()=>active.privateMarker,reset:()=>active=null};`);
 const thread="pair:a:b",m=model(thread),identity="Conversation "+thread;
 m.markPrivate("pair:other:b","Conversation pair:other:b");assert.deepEqual(m.writes,[]);
 m.markPrivate(thread,identity);const current=m.current();assert.deepEqual(current,{thread,identity});assert.deepEqual(m.writes,[identity]);
 m.markPrivate(thread,identity);assert.equal(m.current(),current);assert.deepEqual(m.writes,[identity]);
 m.markPrivate(thread);assert.deepEqual(m.current(),{thread,identity:""});assert.deepEqual(m.writes,[identity,""]);
 m.reset();m.markPrivate(thread,identity);assert.deepEqual(m.writes,[identity,""]);
});

test("Exact current pair title and initials reconcile independently of unchanged or retired collision mark",async()=>{
 const ui=fs.readFileSync(path.join(__dirname,"../portal/ui.js"),"utf8"),{avatarInitials}=await import("data:text/javascript;base64,"+Buffer.from(ui).toString("base64"));
 const start=source.indexOf("  function markPrivate("),end=source.indexOf("  function channelIdentity(",start);
 const model=Function("thread","avatarInitials",`let active={title:"Alex & Sam",privateMarker:{thread,identity:"Conversation "+thread}},writes=[];
 const fields={person:{textContent:"Alex & Sam"},"chat-avatar":{textContent:avatarInitials(active.title)}};
 const $=id=>fields[id],text=(id,value)=>{fields[id].textContent=value;writes.push([id,value]);},identifyContact=value=>writes.push(["marker",value]);
 `+source.slice(start,end)+`return {markPrivate,writes,fields,current:()=>active,reset:()=>active=null};`);
 const thread="pair:a:b",m=model(thread,avatarInitials),identity="Conversation "+thread;
 m.markPrivate("pair:other:b",identity,"Other title");assert.deepEqual(m.writes,[]);
 m.markPrivate(thread,identity,"Jo & Sam");assert.equal(m.current().title,"Jo & Sam");
 assert.equal(m.fields.person.textContent,"Jo & Sam");assert.equal(m.fields["chat-avatar"].textContent,avatarInitials("Jo & Sam"));
 assert.deepEqual(m.writes,[["person","Jo & Sam"],["chat-avatar",avatarInitials("Jo & Sam")]]);
 m.markPrivate(thread,identity,"Jo & Sam");assert.equal(m.writes.length,2);
 m.markPrivate(thread,"","Jo & Sam");assert.deepEqual(m.writes.at(-1),["marker",""]);assert.equal(m.writes.length,3);
 m.markPrivate(thread,"","Jane & Sam");assert.equal(m.fields.person.textContent,"Jane & Sam");assert.equal(m.writes.length,4,"same initials do not repaint");
 m.reset();m.markPrivate(thread,identity,"Former label");assert.equal(m.writes.length,4);
});

test("Exact former direct private marker shares the same read-only projection",()=>{
 const thread="dm:former-one",identity="Conversation "+thread,marker={thread,identity};
 assert.deepEqual(project(thread,marker,"",null,null,new Map()),{initial:identity,redrawn:identity});
 assert.equal(project("dm:former-two",marker,"",null,null,new Map()).redrawn,"");
 assert.deepEqual(project(thread,null,"",null,null,new Map()),{initial:"",redrawn:""});
});
