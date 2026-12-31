// Pure exact backend/portal validation of fictional text-only decks.
// Import no backend runtime and execute no presentation/media operations.
const {test}=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const {spawnSync}=require("node:child_process"),{pathToFileURL}=require("node:url");
const root=path.resolve(__dirname,"..");
const backend=String.raw`
import ast,json,re,sys
with open(sys.argv[1],encoding='utf-8') as f: tree=ast.parse(f.read())
funcs=[node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name in ('_text','_valid')]
assert len(funcs)==2
ns={'re':re};exec(compile(ast.Module(body=funcs,type_ignores=[]),'exact_labels','exec'),ns)
presentation=next(node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name=='presentation')
valid=next(node for node in ast.walk(presentation) if isinstance(node,ast.Assign) and isinstance(node.targets[0],ast.Name) and node.targets[0].id=='valid')
expr=compile(ast.Expression(valid.value),'exact_deck_predicate','eval')
print(json.dumps([bool(eval(expr,{**ns,'camera':False,'live':False,'clip':False,'deck':d})) for d in json.load(sys.stdin)]))
`;
const fixture=()=>({title:"Fictional workshop",steps:[{title:"Read evidence",text:"Compare these fictional results.",items:["First","Second"]}]});
const builders=[d=>v=>d.title=v,d=>v=>d.steps[0].title=v,d=>v=>d.steps[0].text=v,d=>v=>d.steps[0].items[0]=v];
function cases(){
  const results=[];
  for(const [i,build] of builders.entries())for(const [label,valid] of [["\ufeff",true],["\ufeffMeaningful",true],["Meaningful\ufeff",true],
    ["\u0085",false],["\u00a0",false],["\ud800",false],["Ordinary",true]]){
    const d=fixture();build(d)(label);results.push({name:"label "+i+" "+JSON.stringify(label),d,valid});
  }
  for(const [i,limit] of [80,64,240,36].entries()){
    for(const [label,valid] of [["😀".repeat(limit),true],["😀".repeat(limit+1),false],["a".repeat(limit),true],["a".repeat(limit+1),false],
      ["abc\u0000",false],["abc\u001f",false],["abc\u007f",false],["abc\u000b",false],["abc\u000c",false],
      ["abc\udfff",false],["\u0085abc\u0085",true],["\u2003\u2028",false],["\t\n\r",false],["abc\nxyz",true]]){
      const d=fixture();builders[i](d)(label);results.push({name:"cap/control "+i+" "+JSON.stringify(label),d,valid});
    }
  }
  for(const count of [0,1,10,11]){const d=fixture();d.steps=Array.from({length:count},()=>fixture().steps[0]);results.push({name:"step count "+count,d,valid:count>=1&&count<=10});}
  for(const count of [0,4,5]){const d=fixture();d.steps[0].items=Array.from({length:count},()=>"Item");results.push({name:"item count "+count,d,valid:count<=4});}
  return results;
}
test("Text-only deck labels match exact server Unicode contract and preserve raw fields",async()=>{
  const {parseDeck}=await import(pathToFileURL(process.env.STUDIO_STAGE_PARENT||path.join(root,"portal/stage.js")));
  const rows=cases(),python=spawnSync(process.env.PYTHON||"python3",["-c",backend,path.join(root,"studio/call_media.py")],{
    input:JSON.stringify(rows.map(x=>x.d)),encoding:"utf8"});
  assert.equal(python.status,0,python.stderr);const accepted=JSON.parse(python.stdout);
  assert.deepEqual(accepted,rows.map(x=>x.valid));
  for(const [i,{d,name,valid}] of rows.entries()){
    const parsed=parseDeck(d);assert.equal(!!parsed,valid,name);
    if(valid)assert.deepEqual(parsed,{title:d.title,steps:d.steps.map(s=>({title:s.title,text:s.text,visual:s.visual??"steps",items:s.items??[]}))},name);
  }
});
