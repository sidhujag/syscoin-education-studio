// Pure, detached actor-label projection. No app, records, callbacks or actions.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {test}=require("node:test");
const source=fs.readFileSync(path.resolve(__dirname,"../portal/learning.js"),"utf8");
const oldHelper=source.match(/^const coordinatorId=.*;$/m)?.[0]||"";
const chooseStart=source.indexOf("  for(const actor of new Set("),chooseEnd=source.indexOf("  box.append(buttons);",chooseStart);
const drawStart=source.indexOf("  const current=[],history=[],quantity=quantityFormatter();",source.indexOf("function studies("));
const drawEnd=source.indexOf("  let index=0;",drawStart);
const emptyStart=source.indexOf("  if(!body.childElementCount)body.append(node",drawEnd);
const emptyEnd=source.indexOf("\n}",emptyStart);
assert.ok(chooseStart>=0&&chooseEnd>chooseStart&&drawStart>chooseEnd&&drawEnd>drawStart&&emptyStart>drawEnd&&emptyEnd>emptyStart);
const make=Function("people","data",oldHelper+`
function study(item,people,ask,commit,now,quantity,coordinator){
 const buttons=[];buttons.append=label=>buttons.push(label);
 const button=label=>label;const question="",askNoop=()=>{throw Error("must remain inert");};
 ${source.slice(chooseStart,chooseEnd)}
 return [...buttons];
}
const quantityFormatter=()=>null,ask=()=>{throw Error("must remain inert")},commit=null,now=null;
${source.slice(drawStart,drawEnd)}
const messages=[],body={childElementCount:current.length+history.length,append:message=>messages.push(message)};
const node=(tag,cls,label)=>label;
${source.slice(emptyStart,emptyEnd)}
return {current,history,messages};
`);
class CountedMap extends Map{
 calls=0;visits=0;
 *values(){this.calls++;for(const value of super.values()){this.visits++;yield value;}}
}
function fixture(size,at){
 return new CountedMap(Array.from({length:size},(_,i)=>["member-"+i,{id:"member-"+i,name:"Person "+i,rank:i===at?"coordinator":"staff"}]));
}
function run(size,at,studies){
 const people=fixture(size,at),result=make(people,{studies});
 const coordinator=at>=0?"member-"+at:undefined,expected={current:[],history:[],messages:[]};
 for(const item of studies){
  const labels=[];
  if(coordinator)labels.push("Ask Person "+at);
  if(people.has(item.lead_id)&&item.lead_id!==coordinator)labels.push("Ask lead");
  (["proposed","running","review"].includes(item.status)?expected.current:expected.history).push(labels);
 }
 if(!studies.length)expected.messages.push("No experiments or outcomes yet."+(coordinator?" Ask the coordinator about a question you want the team to test.":""));
 assert.deepEqual(result,expected);
 return {calls:people.calls,visits:people.visits};
}
test("One coordinator lookup preserves every actor label and ordering",()=>{
 const rows=Array.from({length:100},(_,i)=>({status:i%2?"review":"kept",lead_id:i%4===0?"member-0":i%4===1?"member-999":i%4===2?"member-12":"unknown"}));
 for(const at of [0,999,-1]){
  const counts=run(1000,at,rows);
  assert.deepEqual(counts,{calls:1,visits:at===-1?1000:at+1},JSON.stringify({at,counts}));
 }
});
test("Empty and singular draws retain coordinator/no-coordinator and lead controls",()=>{
 for(const at of [0,2,-1])for(const rows of [[],[{status:"proposed",lead_id:"member-0"}],[{status:"kept",lead_id:"unknown"}]]){
  assert.deepEqual(run(3,at,rows),{calls:1,visits:at===-1?3:at+1});
 }
 assert.deepEqual(run(0,-1,[]),{calls:1,visits:0});
});
