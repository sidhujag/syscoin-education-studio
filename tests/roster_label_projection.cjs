// Pure fictional label snapshots; no roster requests, application or actions.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {test}=require("node:test");
const root=path.resolve(__dirname,".."),source=name=>fs.readFileSync(path.join(root,"portal",name),"utf8");
const ui=import("data:text/javascript;base64,"+Buffer.from(source("ui.js")).toString("base64"));
const fixture=n=>Array.from({length:n},(_,i)=>({id:`fiction-${i}`,name:i%5===0?"École":"Person "+i,
  role:"Reviewer "+i%7,sector:i%2?"studio":"Research",status:"ready",portrait:"old"}));
const roster=rows=>new Map(rows.map(row=>[row.id,row])).values();

test("A status-only roster redraw reuses one exact label projection",async()=>{
  const {memberDisambiguators,projectMemberLabels}=await ui;
  for(const n of [0,20,1000]){
    const rows=fixture(n),first=projectMemberLabels(roster(rows));
    assert.deepEqual([...first.labels],[...memberDisambiguators(roster(rows))]);
    const next=rows.map(row=>({...row,status:"busy",portrait:"new",manager_id:"other"}));
    assert.strictEqual(projectMemberLabels(roster(next),first),first);
    assert.deepEqual([...first.labels],[...memberDisambiguators(roster(next))]);
    // A new page/session never inherits an earlier label snapshot.
    first.labels.clear();
    const reset=projectMemberLabels(roster(next),undefined);
    assert.notStrictEqual(reset,first);
    assert.deepEqual([...reset.labels],[...memberDisambiguators(roster(next))]);
  }
});

test("Every exact label field, order and membership change recomputes without stale aliases",async()=>{
  const {memberDisambiguators,projectMemberLabels}=await ui;
  const rows=[
    {id:"fiction-a",name:"École",role:"Reader",sector:"studio"},
    {id:"fiction-b",name:"E\u0301cole",role:"Reader",sector:"Coordination"},
    {id:"fiction-c",name:"École · Reader · Coordination · fiction-a",role:"",sector:""},
    {id:"fiction-d",name:"\u200b\u2800",role:"Reader",sector:null},
    {id:"fiction-e",name:"Case",role:null,sector:undefined},
    {id:"fiction-f",name:"case",role:"",sector:""}
  ];
  let inputs=rows,previous=projectMemberLabels(roster(rows));
  const compare=(next,reuse=false)=>{
    const projected=projectMemberLabels(roster(next),previous);
    assert.deepEqual([...projected.labels],[...memberDisambiguators(roster(next))]);
    if(reuse)assert.strictEqual(projected,previous);else assert.notStrictEqual(projected,previous);
    previous=projected;inputs=next;
  };
  compare(inputs.map(row=>({...row,status:"changed"})),true);
  for(const [field,value] of [["name","école"],["role","Reader · fiction-c"],["sector","studio"],["id","fiction-z"]]){
    compare(inputs.map((row,i)=>i===2?{...row,[field]:value}:row));
  }
  compare(inputs.slice().reverse());
  compare(inputs.slice(1));
  compare([...inputs,{id:"fiction-g",name:"\u200b",role:"",sector:""}]);
  compare(inputs.map((row,i)=>i===0?{...row,role:""}:row));
  compare(inputs.map((row,i)=>i===0?{...row,role:undefined}:row));
  compare([]);
  compare(rows);
  // A changed source object cannot mutate the retained field snapshot.
  inputs[0].name="New name";compare(inputs);
});

test("The page owns the projection and resets it with current labels",()=>{
  const app=source("app.js");
  assert.match(app,/let rosterLabelProjection;/);
  assert.match(app,/rosterLabels\.clear\(\);rosterLabelProjection=undefined;/);
  assert.match(app,/roster=new Map\(state\.members\.map\(p=>\[p\.id,p\]\)\);\s*rosterLabelProjection=projectMemberLabels\(roster\.values\(\),rosterLabelProjection\);\s*rosterLabels=rosterLabelProjection\.labels;/);
});
