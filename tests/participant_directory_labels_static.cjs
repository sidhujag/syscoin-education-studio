// Exact fictional directory label projection; no participant read or action.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {test}=require("node:test");
const portal=path.resolve(__dirname,"../portal"),read=name=>fs.readFileSync(path.join(portal,name),"utf8");
const source=read("participants.js"),owner=source.match(/  const owner=\{id:"owner",name:"Owner"\};/)[0];
const projection=source.slice(source.indexOf("  let directoryNames="),source.indexOf("  const workerNames="));
const refresh=source.match(/^\s*(directoryNames=memberLabels\(\)|refreshDirectoryNames\(\));channelLabels=/m)[1];
const reset=source.match(/directoryNames.clear\(\);(?:directoryNameFields=null;)?/)[0];
assert.match(source,/directoryMembers=new Map\(overview.members.map\(p=>\[p.id,p\]\)\)/);
const ui=import("data:text/javascript;base64,"+Buffer.from(read("ui.js")).toString("base64"));
function context({identitySuffixes,line}){
  return Function("identitySuffixes","line",owner+"\nlet overview;\n"+projection+
    ";return {update(members){overview={members};"+refresh+";return directoryNames;},fresh:memberLabels,clear(){"+reset+"}};")
    (identitySuffixes,line);
}
const fixture=n=>Array.from({length:n},(_,i)=>({id:"fictional:"+i,
  name:i%35===0?"École sample":i%35===1?"E\u0301cole sample":i%35===2?"同じ名前":"Fictional reader "+i,working:false}));
const exact=(actual,expected)=>assert.deepEqual([...actual],[...expected]);

test("Status-only participant directory refresh reuses the exact default label map",async()=>{
  const helpers=await ui;
  for(const n of [0,100,1000]){
    const ctx=context(helpers),rows=fixture(n),first=ctx.update(rows);
    exact(first,ctx.fresh());
    const next=rows.map(row=>({...row,working:true,role:"Other",sector:"Other",portrait:"changed",manager_id:"new"}));
    assert.strictEqual(ctx.update(next),first);
    exact(first,ctx.fresh());
    ctx.clear();assert.equal(first.size,0);
    const reset=ctx.update(next);assert.notStrictEqual(reset,first);exact(reset,ctx.fresh());
  }
});

test("Each ordered raw identity/name change recomputes the exact current labels",async()=>{
  const ctx=context(await ui);
  let rows=[
    {id:"fictional-a",name:"École"},{id:"fictional-b",name:"E\u0301cole"},
    {id:"fictional-c",name:"École · fictional-a"},{id:"fictional-d",name:"Owner"},
    {id:"fictional-e",name:"\u200b\u2800"},{id:"fictional-f",name:"Case"},
    {id:"fictional-g",name:"case"},{id:"fictional-h",name:"Unique"}
  ],previous=ctx.update(rows);
  const change=next=>{rows=next;const value=ctx.update(rows);assert.notStrictEqual(value,previous);exact(value,ctx.fresh());previous=value;};
  change(rows.map((row,i)=>i===0?{...row,name:"E\u0301cole"}:row));
  change(rows.map((row,i)=>i===1?{...row,id:"fictional-new"}:row));
  change([...rows].reverse());change(rows.slice(1));change([...rows,{id:"guest-name",name:"Unique"}]);
  change([...rows,{...rows[0],name:"Duplicate exact ID"}]);change([...rows].reverse());
  rows[0].name="Edited in place";change(rows);change([]);change(fixture(7));
});

test("Current guest and reserved labels cannot pollute the default directory projection",async()=>{
  const helpers=await ui,ctx=context(helpers),rows=[{id:"fictional-a",name:"École"},{id:"fictional-b",name:"Unique"}];
  const initial=ctx.update(rows),snapshot=[...initial];
  const guests=[{id:"guest:1",name:"E\u0301cole"},{id:"guest:2",name:"Unique"}],reserved=[["held:1","École · fictional-a"]];
  const combined=ctx.fresh(guests,reserved);
  const all=[{id:"owner",name:"Owner"},...rows,...guests],marks=helpers.identitySuffixes(all,p=>p.name,p=>p.id,{reserved});
  exact(combined,new Map(all.map(p=>[p.id,{label:helpers.line(p.name,marks.get(p.id)),suffix:marks.get(p.id)}])));
  assert.notDeepEqual([...combined].slice(0,3),snapshot);
  assert.strictEqual(ctx.update(rows.map(p=>({...p,working:true}))),initial);
  assert.deepEqual([...initial],snapshot);
  exact(ctx.fresh([],[[ "held:2","Unique" ]]),new Map([["owner",{label:"Owner",suffix:undefined}],
    ["fictional-a",{label:"École",suffix:undefined}],["fictional-b",{label:"Unique · fictional-b",suffix:"fictional-b"}]]));
  assert.strictEqual(ctx.update(rows),initial);
  exact(initial,new Map(snapshot));
});
