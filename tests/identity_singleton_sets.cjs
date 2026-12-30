// Pure fictional labels and structural allocation counts; no app or actions.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {test}=require("node:test"),source=fs.readFileSync(path.resolve(__dirname,"../portal/ui.js"),"utf8");
const ui=import("data:text/javascript;base64,"+Buffer.from(source).toString("base64"));
const definition=source.slice(source.indexOf("export function identitySuffixes"),source.indexOf("// Equivalence is not")).replace("export function","function");

test("Singleton label groups do not allocate an identity set",async()=>{
  const {identitySuffixes,visibleName,line}=await ui;
  for(const mixed of [false,true]){
    const rows=Array.from({length:1000},(_,i)=>({id:"fictional:"+i,
      name:mixed&&i%35===0?"École":mixed&&i%35===1?"E\u0301cole":"Sample "+i}));
    const groupSizes=[];
    class CountingSet extends Set{
      constructor(values){super(values);if(Array.isArray(values))groupSizes.push(values.length);}
    }
    const instrumented=Function("Set","visibleName","line",definition+";return identitySuffixes;")(CountingSet,visibleName,line);
    const options={labels:(p,mark)=>[line(p.name,mark),line(p.name,p.id,mark),line("#"+p.name,mark),line("Name",p.name,mark),line("# "+p.name,mark)]};
    assert.deepEqual([...instrumented(rows,p=>p.name,p=>p.id,options)],[...identitySuffixes(rows,p=>p.name,p=>p.id,options)]);
    if(mixed)assert.ok(groupSizes.length>0&&groupSizes.every(n=>n>1),JSON.stringify({groups:groupSizes.length,singletons:groupSizes.filter(n=>n===1).length}));
    else assert.equal(groupSizes.length,0,"five unique display variants need no per-group identity Set");
  }
});

test("Reserved singleton labels, duplicate destinations, empty labels and collisions keep exact suffixes",async()=>{
  const {identitySuffixes}=await ui;
  const rows=[{id:"a",name:"École"},{id:"b",name:"E\u0301cole"},{id:"c",name:"École · a"},
    {id:"d",name:"\u200b\u2800"},{id:"e",name:"Case"},{id:"f",name:"case"},{id:"a",name:"École"},
    {id:"g",name:"# École"},{id:"h",name:"Owner"}];
  const project=(options={})=>[...identitySuffixes(rows,p=>p.name,p=>p.id,options)];
  const reserved=[["z","Owner"],["q","École · a"]],initial=new Map([["c","existing"]]);
  assert.deepEqual(project(),[["a","a"],["b","b"],["d","d"],["e","e"],["f","f"],["c","c"]]);
  assert.deepEqual(project({initial}),[["c","existing"],["a","a"],["b","b"],["d","d"],["e","e"],["f","f"]]);
  assert.deepEqual(project({reserved}),[["a","a · Option 1"],["b","b"],["c","c"],["d","d"],["e","e"],["f","f"],["h","h"]]);
  assert.deepEqual(project({reserved,initial}),[["c","existing"],["a","a · Option 1"],["b","b"],["d","d"],["e","e"],["f","f"],["h","h"]]);
  assert.deepEqual([...initial],[["c","existing"]]);
  const repeats=[{id:"a",name:"Same"},{id:"a",name:"Same"},{id:"b",name:"Unique"}];
  assert.deepEqual([...identitySuffixes(repeats,p=>p.name,p=>p.id)],[]);
  const blanks=[{id:"a",name:""},{id:"a",name:"\u200b"},{id:"b",name:"\u2800"}];
  assert.deepEqual([...identitySuffixes(blanks,p=>p.name,p=>p.id)],[["a","a"],["b","b"]]);
});
