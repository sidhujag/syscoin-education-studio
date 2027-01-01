// Exact detached native-option factory projection only. Existing lawful
// server-<16 hex> display slot IDs, fictional metadata; no Resource runtime,
// provider, actual connection, credential, action or request.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict"),{test}=require("node:test");
const root=path.join(__dirname,"../portal"),source=fs.readFileSync(path.join(root,"resources.js"),"utf8"),ui=import("data:text/javascript;base64,"+Buffer.from(fs.readFileSync(path.join(root,"ui.js"),"utf8")).toString("base64"));
const a=source.indexOf("const addServerLabel="),b=source.indexOf("export function resourcePanel",a),c=source.indexOf("  function syncServers("),d=source.indexOf("  const saveOrigin=",c);
assert.ok(a>=0&&b>a&&c>=0&&d>c);
async function fixture(){
 const {identitySuffixes,authoredDisplayName,line}=await ui;let allocations=0,replacements=0,individual=0;
 class Option{
  constructor(text,id){allocations++;this.textContent=text;this.value=id;this.disabled=false;this.defaultSelected=false;}
  hasAttribute(name){assert.equal(name,"label");return !!this.labelAttribute;}
  replaceWith(option){individual++;const i=select.options.indexOf(this);assert.ok(i>=0);select.options[i]=option;}
 }
 const select={options:[],value:"",replaceChildren(...options){replacements++;this.options=options;},set selectedIndex(i){this.value=this.options[i]?.value||"";}};
 const make=Function("$","identitySuffixes","authoredDisplayName","line","Option",source.slice(a,b)+source.slice(c,d)+"\nlet inventory;return (next,selected)=>{inventory={servers:next};syncServers(selected);};");
 const draw=make(id=>{assert.equal(id,"server");return select;},identitySuffixes,authoredDisplayName,line,Option);
 return {draw,select,counts:()=>({allocations,replacements,individual})};
}
// The same 100/300 exact display rows and title collision as existing
// mounted test Resources · exact native server options survive unchanged reports.
const inventory=count=>Object.fromEntries(Array.from({length:count},(_,i)=>["server-"+i.toString(16).padStart(16,"0"),{revision:1,configured:true,mode:"reporter",label:"Fictional build "+(i<2?"shared":i),online:true,last_seen:1800000000,metrics:{cores:4}}]));
for(const count of [100,300])test("One changed exact Resources option label in a lawful current inventory "+count,async()=>{
 const f=await fixture(),servers=inventory(count),ids=Object.keys(servers),selected=ids[Math.floor(count/2)];
 assert.ok(ids.every(id=>/^server-[0-9a-f]{16}$/.test(id)));
 f.draw(servers,selected);const initial=f.counts(),old=[...f.select.options],shown=old.map(o=>[o.value,o.textContent]);
 assert.equal(initial.allocations,count+1);assert.equal(f.select.value,selected);assert.equal(shown[0][1],"Fictional build shared · "+ids[0]);assert.equal(shown[1][1],"Fictional build shared · "+ids[1]);
 assert.deepEqual(shown.at(-1),["new","+ Add a server"]);
 servers[selected]={...servers[selected],metrics:{cores:9}};f.draw(servers,selected);const equal=f.counts();assert.deepEqual(equal,initial);assert.ok(f.select.options.every((o,i)=>o===old[i]));
 servers[selected]={...servers[selected],revision:2,label:"Fictional build shared"};f.draw(servers,selected);const changed=f.counts(),next=f.select.options;
 assert.equal(f.select.value,selected);assert.deepEqual(next.map(o=>o.value),old.map(o=>o.value));
 assert.equal(next.find(o=>o.value===selected).textContent,"Fictional build shared · "+selected);
 assert.deepEqual(next.filter(o=>o.value!==selected).map(o=>[o.value,o.textContent]),shown.filter(([id])=>id!==selected));
 const retained=next.filter((o,i)=>o===old[i]).length;
 console.log("RESOURCE_ONE_LABEL",JSON.stringify({count,initial,equalDelta:{allocations:equal.allocations-initial.allocations,replacements:equal.replacements-initial.replacements},changedDelta:{allocations:changed.allocations-equal.allocations,replacements:changed.replacements-equal.replacements},retained,current:selected,unchangedLabelCount:count}));
 assert.ok(next.find(o=>o.value===selected)!==old[ids.indexOf(selected)]);
 const renameCost={allocations:changed.allocations-equal.allocations,replacements:changed.replacements-equal.replacements,individual:changed.individual-equal.individual};
 // Existing collision group shrinks from three to two; exactly the renamed
 // choice changes its label. Keep all others including selected and Add.
 const previous=[...next],beforeUnrelated=f.counts(),other=ids[1];
 servers[other]={...servers[other],revision:2,label:"Fictional build unrelated"};
 f.draw(servers,selected);
 const changedOther=f.counts(),current=[...f.select.options];
 assert.equal(f.select.value,selected);
 assert.equal(current[1].textContent,"Fictional build unrelated");
 assert.equal(current[0].textContent,"Fictional build shared · "+ids[0]);
 assert.equal(current[ids.indexOf(selected)].textContent,"Fictional build shared · "+selected);
 const unrelatedCost={allocations:changedOther.allocations-beforeUnrelated.allocations,replacements:changedOther.replacements-beforeUnrelated.replacements,individual:changedOther.individual-beforeUnrelated.individual};
 assert.equal(current[ids.indexOf(selected)].value,selected);
 const reorderCycleStart=f.counts();
 // The actual option renderer also preserves the exact selected raw value
 // after reorder and falls to the first surviving option after retirement.
 const reordered=Object.fromEntries(Object.entries(servers).reverse());f.draw(reordered,selected);assert.equal(f.counts().allocations-reorderCycleStart.allocations,count+1);assert.equal(f.counts().replacements-reorderCycleStart.replacements,1);assert.deepEqual(f.select.options.map(o=>o.value),[...ids].reverse().concat("new"));assert.equal(f.select.value,selected);
 delete reordered[selected];f.draw(reordered,selected);assert.equal(f.select.value,ids.at(-1));
 f.draw({},f.select.value);assert.deepEqual(f.select.options.map(o=>o.value),["new"]);assert.equal(f.select.value,"new");
 assert.deepEqual(renameCost,{allocations:1,replacements:0,individual:1});
 assert.equal(retained,count);
 assert.deepEqual(unrelatedCost,{allocations:1,replacements:0,individual:1});
 assert.ok(current.every((o,i)=>i===1?o!==previous[i]:o===previous[i]));
});
test("Same-order option state and collision retirement exact controls",async()=>{
 const f=await fixture(),servers=inventory(4),ids=Object.keys(servers),selected=ids[3];
 f.draw(servers,selected);
 const old=[...f.select.options],before=f.counts();
 servers[ids[1]]={...servers[ids[1]],revision:2,label:"Fictional build distinct"};
 f.draw(servers,selected);const after=[...f.select.options],counts=f.counts();
 assert.equal(after[0].textContent,"Fictional build shared");
 assert.equal(after[1].textContent,"Fictional build distinct");
 assert.equal(f.select.value,selected);
 assert.equal(counts.allocations-before.allocations,2);
 assert.ok(after.every((o,i)=>i<2?o!==old[i]:o===old[i]));
 after[0].disabled=true;after[1].defaultSelected=true;after[2].labelAttribute=true;
 f.draw(servers,selected);
 assert.ok(f.select.options.every(o=>!o.disabled&&!o.defaultSelected&&!o.hasAttribute("label")));
 assert.ok(f.select.options.every((o,i)=>i<3?o!==after[i]:o===after[i]));
 assert.equal(f.counts().allocations-counts.allocations,3);
 assert.equal(f.select.value,selected);
});
