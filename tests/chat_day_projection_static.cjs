// Actual passive Chat day insertion loop, fictional timestamps only.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict"),{test}=require("node:test");
const source=fs.readFileSync(path.join(__dirname,"../portal",process.env.STUDIO_CHAT_SOURCE||"chat.js"),"utf8");
const start=source.indexOf("    const entries=[];\n    ",source.indexOf("function draw(list,decorate,visible){"));
const end=source.indexOf("    entries.push(...unsent.keys());",start);
assert.ok(start>=0&&end>start);
const draw=Function("rows","lines","passiveMarker","unsent","Date","Intl",source.slice(start,end)+"\nreturn entries;");
function fixture(timestamps,markers=[]){
 let individual=0,formatters=0,formatted=0;
 const rows=timestamps.map(created_at=>({created_at})),lines=rows.map((row,i)=>({tagName:"ARTICLE",i}));
 for(const [index,marker] of [...markers].reverse())lines.splice(index,0,marker);
 const DateClass=class extends Date{toLocaleDateString(...args){individual++;return super.toLocaleDateString(...args);}};
 const DateTimeFormat=function(...args){formatters++;const native=new Intl.DateTimeFormat(...args);return {format(date){formatted++;return native.format(date);}};};
 const result=draw(rows,lines,(kind,key,label)=>({kind,key,label}),new Map(),DateClass,{DateTimeFormat});
 return {result,individual,formatters,formatted};
}
const stamp=(month,day,hour=12)=>Date.UTC(2026,month,day,hour)/1000;
const label=date=>date.toLocaleDateString([],{month:"short",day:"numeric",year:"numeric"});
test("One local day formatter per changed ordinary long Chat page",()=>{
 const times=Array.from({length:64},(_,i)=>stamp(0,i+1)),actual=fixture(times);
 const expected=times.flatMap((t,i)=>{const date=new Date(t*1000);return [{kind:"message-day",key:date.toDateString(),label:label(date)},{tagName:"ARTICLE",i}];});
 assert.deepEqual(actual.result,expected);
 console.log("CHAT_DAY_FORMAT_CALLS",{individual:actual.individual,formatters:actual.formatters,formatted:actual.formatted});
 assert.equal(actual.individual,0);assert.equal(actual.formatters,1);assert.equal(actual.formatted,64);
});
test("Day caption boundaries preserve invalid, duplicate and local date changes",()=>{
 const prior=process.env.TZ;
 try{
  for(const zone of ["UTC","America/Los_Angeles","Asia/Kolkata"]){
   process.env.TZ=zone;
   const times=[stamp(0,1,1),stamp(0,1,12),NaN,stamp(0,1,13),stamp(0,2,1),stamp(0,2,14),Date.UTC(2027,0,1)/1000,Date.now()/1000];
   let day;const expected=[];
   for(const [i,t] of times.entries()){
    const date=new Date(t*1000),key=date.toDateString();
    if(Number.isFinite(date.getTime())&&key!==day){day=key;expected.push({kind:"message-day",key,label:label(date)});}
    expected.push({tagName:"ARTICLE",i});
   }
   const actual=fixture(times);assert.deepEqual(actual.result,expected);
   if(!process.env.STUDIO_CHAT_SOURCE){assert.equal(actual.formatters,1);assert.equal(actual.individual,0);}
  }
  const empty=fixture([]);assert.deepEqual(empty.result,[]);assert.equal(empty.formatters,0);
 }finally{if(prior===undefined)delete process.env.TZ;else process.env.TZ=prior;}
});

test("Membership markers remain between exact authored rows and day boundaries",()=>{
 const times=[stamp(0,1),stamp(0,1,13),stamp(0,2)];
 const first={tagName:"P",identity:"fictional marker 1"},second={tagName:"P",identity:"fictional marker 2"};
 const actual=fixture(times,[[1,first],[2,second]]);
 const marker=t=>{const date=new Date(t*1000);return {kind:"message-day",key:date.toDateString(),label:label(date)};};
 assert.deepEqual(actual.result,[marker(times[0]),{tagName:"ARTICLE",i:0},first,{tagName:"ARTICLE",i:1},second,marker(times[2]),{tagName:"ARTICLE",i:2}]);
});
