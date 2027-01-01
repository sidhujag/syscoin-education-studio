// Detached actual Board card owner/location projection with fictional labels.
// No workspace records, routes, actions, or mounted workflow.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {test}=require("node:test");
const portal=path.resolve(__dirname,"../portal"),read=name=>fs.readFileSync(path.join(portal,name),"utf8");
const source=read("team-board.js"),start=source.indexOf("    const who=id=>person(id)?contact(person(id),true):");
const end=source.indexOf('    const b=action("",()=>task(item.key,b),"team-card");',start);
assert.ok(start>=0&&end>start);
const block=source.slice(start,end),locationStart=source.indexOf("    if(location){",end);
const locationEnd=source.indexOf("    // Clamped authored text",locationStart);
assert.ok(locationStart>end&&locationEnd>locationStart);
const locationBlock=source.slice(locationStart,locationEnd);
const app=read("app.js"),contactStart=app.indexOf("const rosterContact="),contactEnd=app.indexOf("const coordinatorId=",contactStart);
assert.ok(contactStart>=0&&contactEnd>contactStart);
const actualContact=app.slice(contactStart,contactEnd);
const ui=import("data:text/javascript;base64,"+Buffer.from(read("ui.js")).toString("base64"));
async function reader(){
 const {departmentName,departmentKeyMark,identitySuffixes,line,visibleName,memberDisplayName,memberDisambiguators,memberIdentity}=await ui;
 const helper=source.slice(source.indexOf("function departmentTitles("),source.indexOf("function showWhen("));
 const people=new Map([
  ["studio-a",{name:"Alex",sector:"studio"}],["studio-b",{name:"Blair",sector:"studio"}],
  ["custom-a",{name:"Casey",sector:"Coordination"}],["custom-b",{name:"Devon",sector:"Coordination"}],
  ["joiner",{name:"Fictional A",sector:"Coordination\u034f"}],["selector",{name:"Fictional B",sector:"Coordination\ufe0e"}],
  ["prefix",{name:"Fictional C",sector:"Department · Coordination"}],["spoof",{name:"Fictional D",sector:"Coordination · studio"}],["spoof-selector",{name:"Fictional E",sector:"Coordination · studio\ufe0e"}],
  ["space",{name:"Fictional F",sector:"A B"}],["braille",{name:"Fictional G",sector:"A\u2800B"}],
  ["plain",{name:"Fictional H",sector:"AB"}],["filler",{name:"Fictional I",sector:"A\u115fB"}],
  ["literal-escape",{name:"Fictional J",sector:"A\\u{2800}B"}],
  ["lower",{name:"Eli",sector:"coordination"}],["engineering",{name:"Fran",sector:"engineering"}],
  ["design",{name:"Gray",sector:"design"}],
  ["comma-a",{name:"Ada",sector:"Data, Research"}],["comma-b",{name:"Bert",sector:"Sales"}],
  ["comma-c",{name:"Cleo",sector:"Data"}],["comma-d",{name:"Dora",sector:"Research, Sales"}],
  ["same-a",{name:"Person 0",role:"Reader",sector:"A B"}],["same-b",{name:"Person 0",role:"Reader",sector:"A\u2800B"}],
  ["same-c",{name:"Person 0",role:"Reader",sector:"Sales"}],["same-d",{name:"Person 0",role:"Reader",sector:"Sales"}],
  ["visible-a",{name:"Same A B",role:"Writer",sector:"Data"}],["visible-b",{name:"Same A\u2800B",role:"Writer",sector:"Data"}],["missing",{name:"Hale"}],
  ["empty",{name:"Indigo",sector:""}],["null",{name:"Jordan",sector:null}]
 ]);
 for(const [id,member] of people){member.id=id;member.role??="Reader";}
 const names={former:"Former label",pending:"\u2800",next:"\u115f",printed:"李华",literal:"pending","studio-a":"\u2800"};
 const node=(tag,cls,value)=>({tag,cls,value,children:[],prepend(...nodes){this.children.unshift(...nodes);}});
 const projection=Function("person","contact","names","departmentName","departmentKeyMark","identitySuffixes","line","visibleName","memberDisplayName","node","item",
  helper+"\nnames=boardLabels(names,person,contact);\n"+block+"\nlet sector;const meta={append:el=>sector=el};"+locationBlock+`
  return {assigned,owners,total,departments,location,title:sector?.title||"",caption:sector?.value||"",
   prefixes:sector?.children.map(({tag,cls,value})=>({tag,cls,value}))||[]};`);
 const show=item=>{
  const rosterLabels=memberDisambiguators(people.values());
  const contact=Function("rosterLabels","memberIdentity",actualContact+"return rosterContact;")(rosterLabels,memberIdentity);
  return projection(id=>people.get(id),(member,compact)=>{
   assert.equal(compact,true);return contact(member,compact);
  },names,departmentName,departmentKeyMark,identitySuffixes,line,visibleName,memberDisplayName,node,item);
 };
 return Object.assign(show,{sector:(id,value)=>people.get(id).sector=value});
}
test("Distinct raw departments sharing a displayed alias retain their true count",async()=>{
 const show=await reader();
 for(const assignees of [["studio-a","custom-a"],["custom-a","studio-a"]]){
  const result=show({assignees});
  assert.deepEqual(result.assigned,assignees);assert.equal(result.total,2);
  assert.deepEqual(result.owners,assignees[0]==="studio-a"?["Alex","Casey"]:["Casey","Alex"]);
  assert.equal(result.departments,2);assert.equal(result.location,"2 departments");
  assert.equal(result.title,assignees[0]==="studio-a"?"Alex @ Coordination <studio>\nCasey @ Coordination":"Casey @ Coordination\nAlex @ Coordination <studio>");
 }
 const mixed=show({assignees:["studio-a","custom-a","lower","studio-b"]});
 assert.equal(mixed.departments,3);assert.equal(mixed.location,"3 departments");
 assert.equal(mixed.title,'Alex @ Coordination <studio>\nCasey @ Coordination <"Coordination"> · Option 1\nEli @ coordination <"coordination"> · Option 2\nBlair @ Coordination <studio>');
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
 assert.equal(show({assignees:["custom-a","lower"]}).title,'Casey @ Coordination <"Coordination"> · Option 1\nEli @ coordination <"coordination"> · Option 2');
 assert.equal(show({assignees:["engineering","design"]}).title,"Fran @ engineering\nGray @ design");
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

test("Complete pairs keep a stable root identity and distinguish visible authored collisions",async()=>{
 const show=await reader(),{visibleName}=await ui;
 const keys=["studio-a","custom-a","joiner","selector","prefix","spoof","spoof-selector","space","braille","plain","filler","literal-escape","lower","engineering","design"];
 const surfaces=title=>title.split("\n").map(label=>visibleName(label).toLowerCase());
 for(const a of keys)for(const b of keys)if(a!==b){
  const result=show({assignees:[a,b]}),back=show({assignees:[b,a]});
  assert.equal(result.departments,2);assert.equal(result.total,2);assert.equal(result.location,"2 departments");
  const labels=surfaces(result.title);assert.equal(labels.length,2);assert.notEqual(labels[0],labels[1],JSON.stringify({a,b,result}));
  assert.deepEqual(back.title.split("\n"),result.title.split("\n").reverse(),JSON.stringify({a,b,result,back}));
  if(a==="studio-a")assert.equal(result.title.split("\n")[0],"Alex @ Coordination <studio>");
  if(b==="studio-a")assert.equal(result.title.split("\n")[1],"Alex @ Coordination <studio>");
  const partial=show({assignees:[a,b],assignee_count:3,department_count:2});
  assert.equal(partial.title,"2 departments");
 }
 const changed=[["studio-a","custom-a"],["studio-a","prefix"],["custom-a","prefix"]].map(assignees=>surfaces(show({assignees}).title).sort().join(", "));
 assert.equal(new Set(changed).size,3);
 assert.equal(show({assignees:["studio-a","engineering"]}).title,"Alex @ Coordination <studio>\nFran @ engineering");
 assert.equal(show({assignees:["engineering","design"]}).title,"Fran @ engineering\nGray @ design");
 assert.equal(show({assignees:["space","braille"]}).title,'Fictional F @ A B\nFictional G @ A\u2800B <"A\\u{2800}B">');
 assert.equal(show({assignees:["plain","filler"]}).title,'Fictional H @ AB\nFictional I @ A\u115fB <"A\\u{115f}B">');
 assert.equal(show({assignees:["braille","literal-escape"]}).title,'Fictional G @ A\u2800B <"A\\u{2800}B">\nFictional J @ A\\u{2800}B');
 assert.equal(show({assignees:["studio-a","spoof"]}).title,"Alex @ Coordination <studio>\nFictional D @ Coordination · studio");
 assert.equal(show({assignees:["studio-a"]}).title,"Coordination");
 for(const id of ["joiner","selector","prefix","spoof","spoof-selector"])assert.equal(show({assignees:[id]}).title,show({assignees:[id]}).location);
});

test("Complete owner rows preserve literal commas and visible assignment changes",async()=>{
 const show=await reader(),{visibleName}=await ui;
 const first=["comma-a","comma-b"],second=["comma-c","comma-d"];
 assert.equal(show({assignees:first}).title,"Ada @ Data, Research\nBert @ Sales");
 assert.equal(show({assignees:second}).title,"Cleo @ Data\nDora @ Research, Sales");
 for(const ids of [first,second])assert.equal(show({assignees:ids.slice().reverse()}).title,show({assignees:ids}).title.split("\n").reverse().join("\n"));
 const before=show({assignees:["space","comma-b"]}),after=show({assignees:["braille","comma-b"]});
 assert.notEqual(visibleName(before.title),visibleName(after.title),"Different represented owners stay distinguishable even when departments look identical");
 const swapped=["space","braille"],old=show({assignees:swapped});
 show.sector("space","A\u2800B");show.sector("braille","A B");
 const next=show({assignees:swapped});
 assert.notEqual(visibleName(old.title),visibleName(next.title),"Retain exact R2 collision markers when the same owners switch simultaneously visible-equivalent sectors");
 assert.equal(next.title,'Fictional F @ A\u2800B <"A\\u{2800}B">\nFictional G @ A B');
 assert.equal(show({assignees:["comma-a","comma-b","former","comma-a"]}).title,"Ada @ Data, Research\nBert @ Sales");
 assert.equal(show({assignees:["comma-a","former","comma-b"]}).title,"Ada @ Data, Research\nBert @ Sales");
 assert.equal(show({assignees:["comma-a","comma-b"],assignee_count:3,department_count:2}).title,"2 departments");
});

test("Actual global roster contact keeps repeated readable names stable across owner swaps",async()=>{
 const show=await reader(),{visibleName}=await ui;
 const first=["same-a","same-c"],second=["same-b","same-d"];
 const a=show({assignees:first}),b=show({assignees:second});
 assert.deepEqual(a.owners,["Person 0 · same-a","Person 0 · same-c"]);
 assert.deepEqual(b.owners,["Person 0 · same-b","Person 0 · same-d"]);
 for(const ids of [first,second]){
  const result=show({assignees:ids}),reverse=show({assignees:ids.slice().reverse()});
  const rows=result.title.split("\n");
  assert.deepEqual(rows.map(row=>row.split(" @ ")[0]),result.owners,"Every exact displayed owner label comes from the same roster projection already used on this card");
  assert.deepEqual(reverse.title.split("\n"),rows.slice().reverse());
  assert.equal(show({assignees:ids,assignee_count:3,department_count:2}).title,"2 departments");
 }
 assert.notEqual(visibleName(a.title),visibleName(b.title));
 const legalA=show({assignees:["visible-a","comma-b"]}),legalB=show({assignees:["visible-b","comma-b"]});
 assert.equal(legalA.owners[0],"Same A B · visible-a");assert.equal(legalB.owners[0],"Same A\u2800B · visible-b");
 assert.notEqual(visibleName(legalA.title),visibleName(legalB.title));
});

test("An unchanged owner moving to a visibly normalized name has a stable exact marker",async()=>{
 const show=await reader(),{visibleName}=await ui,assignees=["comma-a","comma-b"];
 show.sector("comma-a","A B");
 const a=show({assignees});assert.equal(a.title,"Ada @ A B\nBert @ Sales");
 show.sector("comma-a","A\u2800B");
 const b=show({assignees});assert.equal(b.title,'Ada @ A\u2800B <"A\\u{2800}B">\nBert @ Sales');
 assert.deepEqual(a.owners,b.owners);assert.notEqual(visibleName(a.title),visibleName(b.title));
 assert.equal(show({assignees,assignee_count:3,department_count:2}).title,"2 departments");
 assert.equal(show({assignees:["comma-a"]}).title,"A\u2800B","Single-sector presentation remains unchanged");
 show.sector("comma-a","AB");
 const c=show({assignees});
 show.sector("comma-a","A\u115fB");
 const d=show({assignees});assert.notEqual(visibleName(c.title),visibleName(d.title));
 show.sector("comma-a","Café");
 assert.equal(show({assignees}).title,"Ada @ Café\nBert @ Sales");
 show.sector("comma-a","Data, Research");
 assert.equal(show({assignees}).title,"Ada @ Data, Research\nBert @ Sales");
});

// Hangul fillers are printable letters and survive the current department
// validator, even when the authored label has no visible glyphs.
for(const [key,mark] of [
 ["\u115f",String.raw`<"\u{115f}">`],
 ["\u1160",String.raw`<"\u{1160}">`],
 ["\u115f\u115f",String.raw`<"\u{115f}\u{115f}">`],
 ["\u115f\u1160",String.raw`<"\u{115f}\u{1160}">`],
 ["\u115f\u2800",String.raw`<"\u{115f}\u{2800}">`],
 ["\u115f".repeat(60),'<"'+String.raw`\u{115f}`.repeat(60)+'">']
])test("Wholly blank single department has compact exact marker "+mark.slice(0,24),async()=>{
 const show=await reader(),{visibleName}=await ui,expected="Department · "+mark;
 assert.equal(visibleName(key),"");
 show.sector("studio-a",key);show.sector("studio-b",key);
 // Keep the existing multi-department title, normal text and partial count.
 const mixed=show({assignees:["studio-a","engineering"]});
 assert.equal(mixed.location,"2 departments");
 assert.equal(mixed.caption,mixed.location);assert.deepEqual(mixed.prefixes,[]);
 assert.equal(mixed.title,"Alex @ "+key+" "+mark+"\nFran @ engineering");
 assert.equal(show({assignees:["studio-a"],assignee_count:4,department_count:2}).title,"2 departments");
 assert.equal(show({assignees:["former"],assignee_count:4,department_count:1}).location,"");
 for(const [item,created] of [
  [{assignees:["studio-a"]},false],
  [{assignees:["studio-a","studio-b"]},false],
  [{assignees:[],creator:"studio-a"},true],
  [{assignees:["studio-a"],assignee_count:4,department_count:1},false]
 ]){
  const result=show(item);
  assert.equal(result.departments,1);
  assert.equal(result.location,mark);assert.equal(result.caption,mark);
  assert.equal(result.title,(created?"Created in ":"")+expected);
  // Preserve the complete spoken department descriptor while the
  // compact, directly painted text is just the exact marker.
  assert.deepEqual(result.prefixes,[{tag:"span",cls:"sr",value:"Department · "}]);
  assert.equal(result.prefixes[0].value+result.caption,expected);
 }
});
test("Ordinary single-department captions keep their authored text and no hidden prefix",async()=>{
 const show=await reader();
 for(const [id,expected] of [["studio-a","Coordination"],["engineering","engineering"],["braille","A\u2800B"]]){
  const result=show({assignees:[id]});
  assert.equal(result.location,expected);assert.equal(result.caption,expected);
  assert.equal(result.title,expected);assert.deepEqual(result.prefixes,[]);
 }
});

test("A department's first painted character survives blank padding without changing its exact title",async()=>{
 const show=await reader();
 for(const [prefix,value] of [["\u2800".repeat(59),"R"],["\u115f".repeat(59),"Z"],
     ["\u2800\u115f","議事録"],["\u2800".repeat(6),"Cloud ☀️"],["\u115f","A\u2800B"]]){
  show.sector("studio-a",prefix+value);
  const result=show({assignees:["studio-a"]});
  assert.equal(result.title,prefix+value);
  assert.equal(result.caption,value);
  assert.deepEqual(result.prefixes,[]);
 }
});

test("Board names remain readable before roster entries arrive",async()=>{
 const show=await reader();
 for(const [assignees,expected] of [
  [["literal","pending"],["pending · literal","pending"]],[["pending"],["pending"]],[["pending","studio-a"],["pending","Alex"]],
  [["studio-a","next"],["Alex","next"]],[["printed","unknown"],["李华","Former member"]]
 ])assert.deepEqual(show({assignees}).owners,expected);
});
