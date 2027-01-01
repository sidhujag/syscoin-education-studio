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

test("The page owns the projection and resets it with current labels",async()=>{
  const app=source("app.js");
  assert.match(app,/let rosterLabelProjection;/);
  assert.match(app,/rosterLabels\.clear\(\);rosterLabelProjection=undefined;/);
  const {projectMemberLabels,memberDisambiguators}=await ui;
  const adopt=app.match(/function adoptRoster\([\s\S]*?\n}/)[0];
  let noticeRefreshes=0;
  const draw=Function("projectMemberLabels","refreshDeliveryNames",`
    let state,calendarTime,roster,rosterLabelProjection,rosterLabels,reportsByManager;
    const calendarNow=()=>null,recordReportDeadlines=()=>{},teamTask=null,thread=null,view="team";
    const closedCalls=new Map(),closedDuringSnapshot=new Set(),plainDrafts=new Map(),branchChoices=new Map();
    ${adopt}
    return members=>{adoptRoster({now:100,members},0);return {roster,rosterLabels,rosterLabelProjection}};
  `)(projectMemberLabels,()=>noticeRefreshes++);
  const rows=fixture(12),first=draw(rows),current=rows.map(row=>({...row,working:true}));
  assert.equal(noticeRefreshes,1);
  const next=draw(current);
  assert.equal(noticeRefreshes,1);
  assert.deepEqual([...next.roster.keys()],rows.map(row=>row.id));
  for(const row of current)assert.strictEqual(next.roster.get(row.id),row);
  assert.strictEqual(next.rosterLabelProjection,first.rosterLabelProjection);
  assert.strictEqual(next.rosterLabels,first.rosterLabels);
  const remaining=current.slice(1),changed=draw(remaining);
  assert.equal(noticeRefreshes,2);
  assert.notStrictEqual(changed.rosterLabelProjection,first.rosterLabelProjection);
  assert.deepEqual([...changed.rosterLabels],[...memberDisambiguators(roster(remaining))]);
});

test("Per-row display projections preserve aliases, reserved and complete-label collisions",async()=>{
 const {memberDisambiguators}=await ui;
 const row=(id,name,role="",sector="")=>Object.freeze({id,name,role,sector});
 const rows=Object.freeze([
  row("a","École","Teacher","studio"),row("b","e\u0301cole","Teacher","Coordination"),
  row("c","École · Teacher · Coordination · a"),row("d","\u200b\u2800","Reader",null),
  row("e","Ada","Math","Research"),row("f","Ada","History","Research"),
  row("g","旧名","Reader"),row("h","❤\ufe0f"),row("i","❤"),
  row("j","مدرسة\u200d","Reader",null),row("k","مدرسة","Reader",null),row("l","Reserved")
 ]);
 // Earlier different names and roles can belong to the same destination.
 const context=Object.freeze([row("a","Ada","Math","Research"),row("g","Harbor","Reader"),
  row("e","Ada","Old","Research"),row("m","旧名","Reader"),row("n","مدرسة","Other",null)]);
 const reserved=[["earlier:3","Reserved"],["earlier:4","Ada · Math · Research · e"]];
 const project=(people=rows,others=context,held=reserved)=>[...memberDisambiguators(people.values(),others.values(),held.values())];
 const expected=[["a","Teacher · Coordination · a"],["b","Teacher · Coordination · b"],["c","c"],["d","Reader · d"],
  ["e","Math · Research · e · Option 5"],["f","History · Research"],["g","Reader · g"],["h","h"],["i","i"],
  ["j","Reader · j"],["k","Reader · k"],["l","l"]];
 assert.deepEqual(project(),expected);
 assert.deepEqual(project(rows,[],[]),expected.filter(([id])=>!["g","l"].includes(id)).map(([id,label])=>[id,id==="e"?"Math · Research":label]));
 assert.deepEqual(project(rows.slice().reverse()),expected.slice().reverse().map(([id,label])=>[id,id==="e"?"Math · Research · e · Option 8":label]));
 assert.deepEqual(project([],context,reserved),[]);
 assert.deepEqual(project([row("solo","Current","Reader")],[row("solo","Current","Old","studio")],[]),[]);
 assert.deepEqual(project([row("solo","Current","Reader")],[row("old","Current","Other","studio"),row("solo","Old","Reader")],[]),[["solo","Reader"]]);
 assert.deepEqual(project([rows[4],rows[4],rows[5]]),[["e","Math · Research · e · Option 1"],["f","History · Research"]]);
});

test("A fresh ordinary label projection normalizes each source name and role only once",async()=>{
 const {memberDisambiguators,projectMemberLabels}=await ui;
 const rows=Array.from({length:250},(_,i)=>({id:"fiction-"+i,name:"Reader "+i,role:"Reviewer",sector:"studio"}));
 const context=rows.slice(0,50).map((p,i)=>({...p,name:"Earlier "+i}));
 const normalize=String.prototype.normalize;
 let calls=0;
 String.prototype.normalize=function(...args){calls++;return normalize.apply(this,args);};
 try{
  assert.deepEqual([...memberDisambiguators(rows.values(),context.values())],[]);
  // Source fields plus distinct consecutive complete label variants.
  assert.ok(calls<=4*rows.length+2*context.length,"normalized "+calls+" display strings");
  calls=0;
  const first=projectMemberLabels(rows.values()),changed=rows.map((p,i)=>i===2?{...p,name:"New name"}:p);
  const second=projectMemberLabels(changed.values(),first);
  assert.notStrictEqual(second,first);
  assert.deepEqual([...first.labels],[]);
  assert.deepEqual([...second.labels],[]);
  assert.ok(calls<=8*rows.length,"normalized "+calls+" fresh snapshot strings");
  calls=0;
  assert.strictEqual(projectMemberLabels(changed.values(),second),second);
  assert.equal(calls,0);
 }finally{String.prototype.normalize=normalize;}
});

test("A pending channel and a namesake DM stay distinct in either order",async()=>{
  const {channelTitle,identitySuffixes,line}=await ui;
  const app=source("app.js");
  const functions=["deliveryWarning","refreshDeliveryNames"].map(name=>
    app.match(new RegExp("function "+name+"\\([\\s\\S]*?\\n}"))[0]).join("\n");
  const title=channelTitle("Work",11,"#","Channel #11");
  for(const order of ["channel","dm"])for(const refused of [true,false]){
    const children=[],alert={children};
    const {deliveryWarning,refreshDeliveryNames}=Function("$","roster","identitySuffixes","line",
      functions+"\nreturn {deliveryWarning,refreshDeliveryNames}")(id=>alert,new Map(),identitySuffixes,line);
    const row=dataset=>({dataset,firstChild:{textContent:deliveryWarning(title,refused)},
      lastElementChild:{ariaDescription:deliveryWarning(title,refused)}});
    const dm=row({recipient:"member-a",destination:title,refused:String(refused)});
    const channel=row({channelLabel:title});
    for(const notice of order==="channel"?[channel,dm]:[dm,channel]){
      children.push(notice);
      refreshDeliveryNames();
    }
    assert.equal(channel.firstChild.textContent,deliveryWarning(title,refused));
    assert.equal(dm.firstChild.textContent,deliveryWarning(line(title,"member-a"),refused));
    for(const item of children)assert.equal(item.lastElementChild.ariaDescription,item.firstChild.textContent);
  }
});

test("A blank review name retains the assigned reviewer instead of an empty label",async()=>{
  const {reviewProgress}=await ui;
  const row={kind:"tool",release:"peer:52:3",state:"checked",reviewer:"member-a",reviews_left:1};
  for(const reviewer_name of ["","\u2800","\u115f\u1160"])
    assert.equal(reviewProgress(Object.freeze({...row,reviewer_name})),"Next review by member-a · 1 approval left");
  assert.equal(reviewProgress({...row,reviewer_name:"\u2800李"}),"Next review by \u2800李 · 1 approval left");
  assert.equal(reviewProgress({...row,reviewer:""}),"Reviewer not assigned · 1 approval left");
  assert.equal(reviewProgress({...row,state:"approved"}),"");
});
