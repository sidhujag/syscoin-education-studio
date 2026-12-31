// Detached exact department filter projection with fictional labels only.
// No roster, registration, application route, callback, or browser.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict"),{test}=require("node:test");
const read=file=>fs.readFileSync(path.join(__dirname,"../portal",file),"utf8"),ui=read("ui.js"),app=read("app.js");
const slice=(s,a,b)=>{const i=s.indexOf(a),j=s.indexOf(b,i);assert.ok(i>=0&&j>i,a);return s.slice(i,j);};
const literal=(s,re)=>{const m=s.match(re);assert.ok(m,String(re));return m[0];};
const definitions=[
 slice(ui,"export const visibleName=","// Reserve complete rendered labels"),
 slice(ui,"export function identitySuffixes(","// Equivalence is not"),
 literal(ui,/^export const authoredDisplayName=.*$/m),
 ui.match(/^export const departmentKeyMark=.*$/m)?.[0]||"",
 literal(ui,/^export const departmentName=.*$/m),literal(ui,/^export const line=.*$/m)
].join("\n").replace(/\bexport /g,"");
const inputs=slice(app,"  const occupied=new Set(state.members.map(p=>p.sector));","  const hint=");
const labelStart=app.includes("  const blankLabels=new Map()")?"  const blankLabels=new Map()":app.includes("  const displayGroup=group=>")?"  const displayGroup=group=>":"  const baseLabel=group=>";
const block=slice(app,labelStart,"  // A new status should not close a department chooser");
const action="    b.onclick=()=>selectDepartment(group);";assert.ok(block.includes(action));
// Construct only the passive labels and native option/button identity properties.
const passive=block.replace(action,"");
const node=(tag,cls,caption="")=>{
 const children=[],attributes={};return {tag,cls,children,attributes,dataset:{},setAttribute:(k,v)=>attributes[k]=v,
  append:child=>children.push(child),get textContent(){return caption+children.map(c=>c.textContent).join("");}};
};
const draw=Function("node",definitions+`\nreturn (sectors,planned,filter,narrow,teamEnabled=true)=>{
 const state={members:sectors.map(sector=>({sector}))},plannedDepartments=()=>planned.map(name=>({name})),narrowRoster={matches:narrow};
 ${inputs}${passive}
 const rows=controls.map(control=>({tag:control.tag,key:menu?control.value:control.dataset.group,label:control.textContent,pressed:control.attributes["aria-pressed"]}));
 return {menu,rows,selected:rows.find(row=>row.key===filter)?.label,normalized:rows.map(row=>visibleName(row.label).toLowerCase())};
};`)(node);
assert.ok(app.includes('host.dataset.group=host.value=filter;'),"The actual native select retains the exact filter value");
assert.ok(app.includes('const scope=teamEnabled&&filter?$("filters").querySelector(\'option:checked,button[aria-pressed="true"]\')?.textContent:"";'),"The directory count uses the exact rendered selected caption");
const raw=["\u115f","\u1160","\u115f\u1160","\u115f\u2800"];
const expected=[String.raw`Department · <"\u{115f}">`,String.raw`Department · <"\u{1160}">`,String.raw`Department · <"\u{115f}\u{1160}">`,String.raw`Department · <"\u{115f}\u{2800}">`];
test("Wholly blank legal department titles get existing exact printable display marks",()=>{
 const results=[];
 for(const [i,key] of raw.entries())for(const narrow of [false,true])for(const occupied of [true,false]){
  const members=occupied?["studio",key,"Research"]:["studio","Research"],planned=occupied?[]:[key],before=JSON.stringify([members,planned]);
  const r=draw(members,planned,key,narrow),row=r.rows.find(x=>x.key===key);
  assert.equal(JSON.stringify([members,planned]),before);assert.equal(row.key,key);
  assert.equal(row.tag,narrow?"option":"button");if(!narrow)assert.equal(row.pressed,"true");
  results.push({key,narrow,occupied,label:row.label,selected:r.selected,normalized:r.normalized,expected:expected[i]+(occupied?"":" · Vacant")});
 }
 console.log("DEPARTMENT_BLANK_PROJECTION",JSON.stringify(results));
 for(const r of results){assert.equal(r.label,r.expected,JSON.stringify(r));assert.equal(r.selected,r.expected);assert.equal(new Set(r.normalized).size,r.normalized.length);}
});
test("Ordinary captions, aliases, vacancy and raw bindings retain their exact bytes",()=>{
 for(const narrow of [false,true]){
  const r=draw(["studio","Coordination","Research"],["Design"],"Coordination",narrow);
  assert.deepEqual(r.rows.map(x=>x.key),["","studio","Coordination","Research","Design"]);
  assert.deepEqual(r.rows.map(x=>x.label),[narrow?"All departments":"Everyone","Coordination","Department · Coordination","Research","Design · Vacant"]);
  assert.equal(r.selected,"Department · Coordination");
  const duplicate=draw(["studio","Coordination","Department · Coordination","Everyone"],[],"Everyone",narrow);
  assert.deepEqual(duplicate.rows.map(x=>x.label),["All departments","Coordination","Department · Coordination · Coordination","Department · Coordination · Department · Coordination","Department · Everyone"]);
  assert.deepEqual(duplicate.rows.map(x=>x.key),["","studio","Coordination","Department · Coordination","Everyone"]);
  const exact=draw(["Café","A\u115fB","회의","Department · U+115F"],[],"A\u115fB",narrow);
  assert.deepEqual(exact.rows.map(x=>x.label),["All departments","Café","A\u115fB","회의","Department · U+115F"]);
  assert.equal(exact.selected,"A\u115fB");
 }
});
test("Different blank public labels and legitimate similar ordinary names do not collide",()=>{
 const members=["studio",raw[0],raw[1],raw[2],raw[3],"Department · U+115F",String.raw`A\u{115f}B`];
 const r=draw(members,[],raw[1],false),labels=["All departments","Coordination",...expected,"Department · U+115F",String.raw`A\u{115f}B`];
 console.log("DEPARTMENT_MIXED_PROJECTION",JSON.stringify(r));
 assert.equal(r.menu,true);assert.deepEqual(r.rows.map(x=>x.key),["",...members]);
 assert.deepEqual(r.rows.map(x=>x.label),labels);assert.equal(r.selected,expected[1]);
 assert.equal(new Set(r.normalized).size,labels.length);
});
test("Maximum legal wholly blank key has a bounded visible representation, without raw-key loss",()=>{
 const key="\u115f".repeat(60),r=draw(["studio",key],[],key,false),expected="Department <1>";
 assert.ok(r.menu);assert.deepEqual(r.rows.map(x=>x.key),["","studio",key]);assert.equal(r.selected,expected);
 assert.equal(r.rows[2].label,expected);assert.ok(r.rows[2].label.length<key.length);
});
test("Ordinary visually equivalent authored labels and pre-Team filter keep existing suffixes",()=>{
 for(const narrow of [false,true]){
  const members=["A B","A\u2800B","AB","A\u115fB"],r=draw(members,[],members[1],narrow);
  assert.deepEqual(r.rows.map(x=>x.key),["",...members]);
  assert.deepEqual(r.rows.map(x=>x.label),[narrow?"All departments":"Everyone",...members.map((name,i)=>name+" · "+name+" · Option "+(i+1))]);
  assert.equal(r.selected,members[1]+" · "+members[1]+" · Option 2");assert.equal(new Set(r.normalized).size,r.rows.length);
 }
 const initial=draw(["Everyone","All departments","studio"],[],"All departments",true,false);
 assert.equal(initial.menu,false);assert.deepEqual(initial.rows.map(x=>x.label),["Everyone","Department · Everyone","All departments","Coordination"]);
 assert.equal(initial.selected,"All departments");
});

test("Long blank ordinals follow sorted current exact keys without changing the selected identity",()=>{
 const first="\u115f".repeat(60),second="\u115f".repeat(59)+"\u1160",earlier="\u115f".repeat(3),short="\u115f";
 const initial=draw(["studio",second,first],[],second,true);
 assert.deepEqual(initial.rows.map(x=>[x.key,x.label]),[["","All departments"],["studio","Coordination"],[second,"Department <2>"],[first,"Department <1>"]]);
 assert.equal(initial.selected,"Department <2>");
 const reordered=draw(["studio",first,second,short],[],second,true);
 assert.equal(reordered.rows.find(x=>x.key===second).label,"Department <2>");assert.equal(reordered.selected,"Department <2>");
 assert.equal(reordered.rows.find(x=>x.key===short).label,expected[0]);
 const added=draw(["studio",second,first,short],[earlier],second,true);
 assert.equal(added.rows.find(x=>x.key===earlier).label,"Department <1> · Vacant");
 assert.equal(added.rows.find(x=>x.key===first).label,"Department <2>");assert.equal(added.rows.find(x=>x.key===second).label,"Department <3>");assert.equal(added.selected,"Department <3>");
 const removed=draw(["studio",second,short],[earlier],second,true);assert.equal(removed.rows.find(x=>x.key===second).label,"Department <2>");assert.equal(removed.selected,"Department <2>");
 const retired=draw(["studio",first,short],[earlier],second,true);assert.equal(retired.selected,"All departments");assert.ok(!retired.rows.some(x=>x.key===second));
});
