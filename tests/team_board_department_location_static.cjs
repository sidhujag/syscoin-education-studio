// Detached actual Board card owner/location projection with fictional labels.
// No workspace records, routes, actions, or mounted workflow.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {test}=require("node:test");
const portal=path.resolve(__dirname,"../portal"),read=name=>fs.readFileSync(path.join(portal,name),"utf8");
const source=read("team-board.js"),start=source.indexOf("    const who=id=>person(id)?contact(person(id),true):");
const end=source.indexOf('    const b=action("",()=>task(item.key,b),"team-card");',start);
assert.ok(start>=0&&end>start);
const block=source.slice(start,end),tooltip=source.match(/^\s*sector.title=[\s\S]*?;$/m)[0];
const ui=import("data:text/javascript;base64,"+Buffer.from(read("ui.js")).toString("base64"));
async function reader(){
 const {departmentName}=await ui;
 const people=new Map([
  ["studio-a",{name:"Alex",sector:"studio"}],["studio-b",{name:"Blair",sector:"studio"}],
  ["custom-a",{name:"Casey",sector:"Coordination"}],["custom-b",{name:"Devon",sector:"Coordination"}],
  ["lower",{name:"Eli",sector:"coordination"}],["engineering",{name:"Fran",sector:"engineering"}],
  ["design",{name:"Gray",sector:"design"}],["missing",{name:"Hale"}],
  ["empty",{name:"Indigo",sector:""}],["null",{name:"Jordan",sector:null}]
 ]);
 const names={former:"Former label"};
 const projection=Function("person","contact","names","departmentName","item",
  block+"\nconst sector={};if(location){"+tooltip+"}return {assigned,owners,total,departments,location,title:sector.title||''};");
 return item=>projection(id=>people.get(id),(member,compact)=>{
  assert.equal(compact,true);return member.name;
 },names,departmentName,item);
}
test("Distinct raw departments sharing a displayed alias retain their true count",async()=>{
 const show=await reader();
 for(const assignees of [["studio-a","custom-a"],["custom-a","studio-a"]]){
  const result=show({assignees});
  assert.deepEqual(result.assigned,assignees);assert.equal(result.total,2);
  assert.deepEqual(result.owners,assignees[0]==="studio-a"?["Alex","Casey"]:["Casey","Alex"]);
  assert.equal(result.departments,2);assert.equal(result.location,"2 departments");
  assert.equal(result.title,assignees[0]==="studio-a"?"Coordination, Department · Coordination":"Department · Coordination, Coordination");
 }
 const mixed=show({assignees:["studio-a","custom-a","lower","studio-b"]});
 assert.equal(mixed.departments,3);assert.equal(mixed.location,"3 departments");
 assert.equal(mixed.title,"Coordination, Department · Coordination, coordination");
});
test("Single labels, exact raw key casing and repeated owners keep existing semantics",async()=>{
 const show=await reader();
 for(const [assignees,departments,location] of [
  [["studio-a"],1,"Coordination"],[["studio-a","studio-b"],1,"Coordination"],
  [["custom-a"],1,"Coordination"],[["custom-a","custom-b"],1,"Coordination"],
  [["studio-a","studio-a"],1,"Coordination"],[["custom-a","lower"],2,"2 departments"],
  [["lower"],1,"coordination"],[["engineering","design"],2,"2 departments"],
  [["missing","empty","null"],0,""],[["studio-a","missing","null"],1,"Coordination"],
  [["former","studio-a"],1,"Coordination"],[["former","unlisted"],0,""]
 ]){
  const result=show({assignees});
  assert.equal(result.departments,departments,JSON.stringify(assignees));
  assert.equal(result.location,location,JSON.stringify(assignees));
  assert.equal(result.total,assignees.length);
 }
 assert.deepEqual(show({assignees:["former","unlisted"]}).owners,["Former label","Former member"]);
 const zero=show({assignees:[null,""],creator:"studio-a"});
 assert.deepEqual(zero.assigned,[]);assert.deepEqual(zero.owners,[]);assert.equal(zero.total,0);
 assert.equal(zero.departments,1);assert.equal(zero.location,"Coordination");assert.equal(zero.title,"Created in Coordination");
 assert.equal(show({assignees:[],creator:"custom-a"}).location,"Coordination");assert.equal(show({assignees:[],creator:"custom-a"}).title,"Created in Coordination");
 assert.equal(show({assignees:[],creator:"lower"}).location,"coordination");
 assert.equal(show({assignees:[],creator:"unlisted"}).location,"");
 assert.equal(show({assignees:["unlisted"],creator:"studio-a"}).location,"");
 assert.equal(show({assignees:["unlisted"],creator:"studio-a"}).title,"");
 for(const assignees of [["studio-a"],["studio-a","studio-b"],["custom-a"],["custom-a","custom-b"]])assert.equal(show({assignees}).title,"Coordination");
 assert.equal(show({assignees:["custom-a","lower"]}).title,"Coordination, coordination");
 assert.equal(show({assignees:["engineering","design"]}).title,"engineering, design");
});
test("A truncated owner list continues to use authoritative department_count",async()=>{
 const show=await reader();
 for(const [assignees,department_count,location] of [
  [["studio-a"],2,"2 departments"],[["studio-a"],1,"Coordination"],
  [["studio-a","custom-a"],1,"Coordination"],[["custom-a","studio-a"],3,"3 departments"],
  [["former"],1,""],[["former"],2,"2 departments"],[["studio-a"],0,""],[["studio-a"],undefined,""]
 ]){
  const result=show({assignees,assignee_count:4,department_count});
  assert.equal(result.total,4);assert.equal(result.departments,department_count);
  assert.equal(result.location,location,JSON.stringify({assignees,department_count}));
  assert.equal(result.title,location,"Partial title must not disclose incomplete sector labels");
 }
 // When every owner is represented, the Board's existing exact local
 // projection wins over a redundant count. Never alter the owner list.
 const full=show({assignees:["studio-a","studio-b"],assignee_count:2,department_count:99});
 assert.deepEqual(full.owners,["Alex","Blair"]);assert.equal(full.departments,1);assert.equal(full.location,"Coordination");
});
