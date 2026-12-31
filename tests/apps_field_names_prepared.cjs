// Exact current result-label projection, no DOM, app call or provider.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {test}=require("node:test");
const portal=path.join(__dirname,"../portal"),apps=fs.readFileSync(path.join(portal,"apps.js"),"utf8"),ui=fs.readFileSync(path.join(portal,"ui.js"),"utf8");
const visible=ui.slice(ui.indexOf("export const visibleName="),ui.indexOf("// Reserve complete rendered labels")).replace("export ","");
const from=apps.indexOf("const label=text=>"),to=apps.indexOf("const id=()=>",from);
assert.ok(from>=0&&to>from);
const definition=apps.slice(from,to);
const exactVisible=Function(visible+";return visibleName")();
function measured(){
  let calls=0,chars=0;
  const fieldNames=Function("visibleName",definition+";return fieldNames")(value=>{
    calls++;chars+=value.length;return exactVisible(value);
  });
  return {fieldNames,metric:()=>({calls,chars})};
}
const exact=key=>JSON.stringify(key).replace(/[^\x21-\x7e]/g,ch=>"\\u"+ch.charCodeAt(0).toString(16).padStart(4,"0"));
const formatted=key=>String(key).replaceAll("_"," ").replace(/^\w/,s=>s.toUpperCase());
test("Result field labels normalize each ordinary formatted key only once",()=>{
  for(const count of [100,190])for(const format of [undefined,String]){
    // Legal complete result under both native and MCP 32KiB result limits;
    // 190 is within the renderer's 200-entry display budget.
    const keys=Array.from({length:count},(_,i)=>"École d’Art مُراجعة 漢字 \u200b ".repeat(3)+i);
    const data=Object.fromEntries(keys.map((key,i)=>[key,i])),raw=JSON.stringify({summary:"Synthetic",data});
    assert.ok(Buffer.byteLength(raw)<=32768);
    const m=measured(),expect=keys.map(key=>[key,{name:(format||formatted)(key),exact:false}]);
    assert.deepEqual([...m.fieldNames(Object.keys(data),format)],expect);
    assert.equal(JSON.stringify({summary:"Synthetic",data}),raw);
    assert.deepEqual(m.metric(),{calls:count,chars:expect.reduce((sum,[,v])=>sum+v.name.length,0)});
  }
});
test("Result labels preserve exact raw keys and all cascading quoted collisions",()=>{
  const chain=["A B","A  B"];
  // Every next key is the previous exact label. Reverse order needs
  // multiple collision passes, so no quoted key may become another's label.
  for(let i=0;i<7;i++)chain.push(exact(chain.at(-1)));
  const additional=["ordinary_key","","\u115f","École","E\u0301cole","A\u2800B"];
  const keys=[...chain,...additional],permutations=[keys,keys.slice().reverse()];
  let seed=1;
  for(let i=0;i<100;i++){
    const copy=keys.slice();
    for(let j=copy.length-1;j>0;j--){
      seed=(seed*1664525+1013904223)>>>0;
      const k=seed%(j+1);[copy[j],copy[k]]=[copy[k],copy[j]];
    }
    permutations.push(copy);
  }
  const values=new Map(keys.map((key,i)=>[key,i]));
  for(const order of permutations)for(const format of [undefined,String]){
    const data=Object.fromEntries(order.map(key=>[key,values.get(key)])),raw=JSON.stringify(data);
    const labels=measured().fieldNames(Object.keys(data),format),expected=order.map(key=>[key,
      key==="ordinary_key"?{name:(format||formatted)(key),exact:false}:{name:exact(key),exact:true}]);
    assert.deepEqual([...labels],expected);
    assert.equal(new Set([...labels.values()].map(v=>exactVisible(v.name))).size,order.length);
    assert.equal(JSON.stringify(data),raw);
    for(const key of order)assert.equal(data[key],values.get(key));
  }
});
