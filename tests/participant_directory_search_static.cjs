// Exact fictional workspace directory search projection. No participant data,
// routes, read operations, or activations.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {test}=require("node:test");
const portal=path.resolve(__dirname,"../portal"),read=name=>fs.readFileSync(path.join(portal,name),"utf8");
const source=read("participants.js");
const body=source.match(/  function directory\(\)\{\n([\s\S]*?)    \/\/ A filtered-out namesake/)[1];
const ui=import("data:text/javascript;base64,"+Buffer.from(read("ui.js")).toString("base64"));
async function filter(){
 const {trimUnicodeWhitespace,memberDiscoveryText,memberMatcher,taskLabel}=await ui;
 return Function("trimUnicodeWhitespace","memberDiscoveryText","memberMatcher","taskState","input","overview",
  body+"\nreturn {q,channels,members,tasks};").bind(null,trimUnicodeWhitespace,memberDiscoveryText,memberMatcher,taskLabel);
}
// The previous category-specific filter is the non-apostrophe parity oracle.
async function previous(){
 const {matchesMember,taskLabel}=await ui;
 const normalize=text=>text.normalize("NFKD").replace(/\p{M}/gu,"").toLowerCase();
 return (input,overview)=>{
  const term=input.value.trim(),q=normalize(term),match=(...texts)=>normalize(texts.join(" ")).includes(q);
  return {q,channels:overview.channels.filter(g=>match(g.title)),
   members:overview.members.filter(p=>matchesMember(p,term)),
   tasks:q?(overview.tasks||[]).filter(t=>match(t.title,t.state,taskLabel(t.state))):[]};
 };
}
const freeze=rows=>Object.freeze(rows.map(Object.freeze));
const member=(id,name,role="Reader",sector="studio")=>({id,name,role,sector});
const marks=["'","‘","’","‛","ʼ","ʻ"];
test("Workspace directory finds the same apostrophe spellings in channels, members and tasks",async()=>{
 const find=await filter();
 const names=marks.map(mark=>"École O"+mark+"Neil");
 const channels=freeze([...names.map(title=>({title})),{title:"École O-Neil"},{title:"École ONeil"}]);
 const members=freeze([...names.map((name,i)=>member("fictional:"+i,name)),member("dash","École O-Neil"),member("none","École ONeil")]);
 const tasks=freeze([...names.map(name=>({title:name+" Review",state:"ready"})),{title:"O-Neil Review",state:"ready"},{title:"ONeil Review",state:"ready"}]);
 const overview=Object.freeze({channels,members,tasks});
 for(const mark of marks){
  const q="O"+mark+"Neil",actual=find({value:q},overview);
  assert.equal(actual.q,"o'neil");
  assert.deepEqual(actual.channels,channels.slice(0,marks.length));
  assert.deepEqual(actual.members,members.slice(0,marks.length));
  assert.deepEqual(actual.tasks,tasks.slice(0,marks.length));
  for(const [result,original] of [[actual.channels,channels],[actual.members,members],[actual.tasks,tasks]])
   result.forEach((row,i)=>assert.strictEqual(row,original[i]));
 }
});
test("Non-apostrophe normalization stays exact except deliberate Unicode whitespace folding",async()=>{
 const find=await filter(),old=await previous();
 const channels=freeze([{title:"Café North Star"},{title:"Cafe\u0301 Star North"},{title:"Ｑｕａｌｉｔｙ #17"},{title:"mañana / review"},{title:"A_B-C.D"},{title:"Ελλάδα"},{title:null},{}]);
 const members=freeze([member("fictional-exact","Star North"),member("latin","Café Reader"),member("greek","Ελλάδα"),member("other","mañana"),member("null",null,null,null)]);
 const tasks=freeze([{title:"North Star",state:"ready"},{title:"Star North",state:"question"},{title:"Café quality #17",state:"working"},{title:"mañana / review",state:"ready"},{title:"A_B-C.D",state:"ready"},{title:null,state:"question"},{state:"changes"}]);
 const overview=Object.freeze({channels,members,tasks});
 for(const value of [""," ","   Café   ","ecole","CAFE","Cafe\u0301","North Star","star north","quality","#17","mañana","MANANA","/ review","_B-C.","ΕΛΛΑΔΑ","fictional-exact","needs clarification","question","changes requested","unrelated","─","-"]){
  assert.deepEqual(find({value},overview),old({value},overview),JSON.stringify(value));
 }
 const contiguous=find({value:"North Star"},overview);
 assert.deepEqual(contiguous.channels,[channels[0]]);
 assert.deepEqual(contiguous.members,[members[0]]);
 assert.deepEqual(contiguous.tasks,[tasks[0]]);
 // The newer directory fold deliberately normalizes repeated Unicode
 // whitespace for all three categories, preserving the earlier token order.
 for(const value of ["North   Star","North\u0085Star","North\u00a0Star","  North\u2003Star  "]){
  assert.deepEqual(find({value},overview),contiguous,JSON.stringify(value));
 }
 const oldSpaced=old({value:"North   Star"},overview);
 assert.deepEqual(oldSpaced.channels,[]);assert.deepEqual(oldSpaced.tasks,[]);assert.deepEqual(oldSpaced.members,[members[0]]);
 const exactID=find({value:"fictional-exact"},overview);
 assert.deepEqual(exactID.members,[members[0]]);assert.deepEqual(exactID.channels,[]);assert.deepEqual(exactID.tasks,[]);
 assert.deepEqual(find({value:"needs clarification"},overview).tasks,[tasks[1],tasks[5]]);
 assert.deepEqual(find({value:"   "},overview).tasks,[]);
 for(const optionalTasks of [undefined,null,[]]){
  const variant={channels,members,tasks:optionalTasks};
  for(const value of ["","  North  ","École","no match"])assert.deepEqual(find({value},variant),old({value},variant));
 }
});
