// Detached source-shaped project summaries and earlier-cohort option labels.
// No account, records, requests, project creation, submission or action.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {test}=require("node:test");
const portal=path.resolve(__dirname,"../portal"),read=name=>fs.readFileSync(path.join(portal,name),"utf8");
const source=read("community.js");
const ui=import("data:text/javascript;base64,"+Buffer.from(read("ui.js")).toString("base64"));
const start=source.indexOf("function section("),end=source.indexOf("function form(",start);
const helper=source.indexOf("function projectLabels(");
const summary=source.match(/^\s*const box=section\(p\.label,true[^\n]+$/m)?.[0];
const optionStart=source.indexOf('      baseline.add(new Option("No baseline",""));');
const optionEnd=source.indexOf("      baseline.parentElement.hidden=",optionStart);
const periodStart=source.indexOf('      box.append(node("small","","Initial week · "');
const periodEnd=source.indexOf("      if(owner){",periodStart);
assert.ok(start>=0&&end>start&&summary&&optionStart>=0&&optionEnd>optionStart&&periodStart>=0&&periodEnd>periodStart);
function node(tag,cls,value){
 const n={tag,parts:value===undefined?[]:[String(value)],append(...parts){this.parts.push(...parts);}};
 Object.defineProperty(n,"textContent",{get(){return this.parts.map(p=>typeof p==="string"?p:p.textContent).join("");}});
 return n;
}
class Option{constructor(text,value){this.text=text;this.value=value;}}
async function render(projects,now=2e6,withBaseline=true){
 const {identitySuffixes,line,localTimestamp}=await ui;
 const dates=new Map(),date=seconds=>{dates.set(seconds,(dates.get(seconds)||0)+1);return localTimestamp(seconds);};
 const projectNamesCode=helper>=0?source.slice(helper,start):"function projectLabels(){return new Map();}";
 const sectionCode=source.slice(start,end),optionCode=source.slice(optionStart,optionEnd);
 const projectNames=Function("projects","identitySuffixes","line","date",projectNamesCode+"\nreturn projectLabels(projects);")(projects,identitySuffixes,line,date);
 const boxes=projects.map(p=>Function("p","projectNames","node",sectionCode+summary+"\nreturn box;")(p,projectNames,node));
 const options=[],baseline={add(option){options.push(option);}};
 if(withBaseline)Function("projects","now","projectNames","baseline","Option","date",optionCode)(projects,now,projectNames,baseline,Option,date);
 const periods=projects.map(p=>{
  const box=node("div");
  Function("box","p","projectNames","node","date",source.slice(periodStart,periodEnd))(box,p,projectNames,node,date);
  return box.parts.map(part=>part.textContent);
 });
 return {boxes,options,periods,dates};
}
const id=n=>n.toString(16).padStart(32,"0");
const project=(n,label,start=1000,end=1209600+start)=>({id:id(n),label,start,initial_end:start+604800,end});
test("Independently legal same and visually equivalent project labels stay distinct",async()=>{
 const {visibleName}=await ui;
 const projects=[project(1,"Fictional Cohort"),project(2,"Fictional Cohort"),
  project(3,"Fictional Cohort\u034f"),project(4,"Fictional Cohort · Project "+id(1)),
  project(5,"Fictional Cohort",2e6,4e6)];
 const {boxes,options}=await render(projects);
 const labels=boxes.map(b=>visibleName(b.textContent).toLowerCase());
 assert.equal(new Set(labels).size,projects.length,JSON.stringify(labels));
 boxes.forEach((b,i)=>{
  assert.equal(b.parts[0].parts[0].tag,"bdi");
  assert.equal(b.parts[0].parts[0].textContent,projects[i].label,"Original authored title must remain intact");
  assert.ok(b.textContent.includes("Project "+projects[i].id));
 });
 assert.deepEqual(options.map(o=>o.value),["",...projects.slice(0,4).map(p=>p.id)]);
 assert.equal(options[0].text,"No baseline");
 assert.equal(new Set(options.map(o=>visibleName(o.text).toLowerCase())).size,options.length);
 const reversed=await render(projects.slice().reverse());
 assert.deepEqual(reversed.boxes.map(b=>b.textContent),boxes.slice().reverse().map(b=>b.textContent));
 assert.deepEqual(reversed.options.slice(1).map(o=>o.value),options.slice(1).reverse().map(o=>o.value));
});
test("Ordinary authorized titles keep old wording, ordering, raw selection values and eligibility",async()=>{
 const {localTimestamp}=await ui;
 const projects=[project(6,"Café learning"),project(7,"Independent notes"),project(8,"In progress",2e6,4e6)];
 const {boxes,options}=await render(projects);
 assert.deepEqual(boxes.map(b=>b.textContent),projects.map(p=>p.label));
 assert.deepEqual(boxes.map(b=>b.parts[0].parts.length),[1,1,1]);
 assert.deepEqual(options.map(o=>[o.text,o.value]),[["No baseline",""],...projects.slice(0,2).map(p=>[p.label+" · "+localTimestamp(p.start),p.id])]);
 // No other project identifier is available to this fictional authorized view.
 const only=await render([projects[0]]);
 assert.equal(only.boxes[0].textContent,projects[0].label);
 assert.equal(only.options[1].value,projects[0].id);
});
test("Visually blank authored title receives only its own exact authorized project identity",async()=>{
 const {visibleName}=await ui;
 const valid=project(9,"\u2800");
 const {boxes,options}=await render([valid,{label:"\u2800",start:1000,initial_end:605800,end:1209600}]);
 assert.equal(boxes[0].parts[0].parts[0].textContent,valid.label);
 assert.ok(visibleName(boxes[0].textContent).includes("Project "+valid.id));
 assert.equal(boxes[1].textContent,"\u2800");
 assert.equal(options[1].value,valid.id);
 assert.ok(!boxes[1].textContent.includes("undefined"));
});

test("Current summaries and baseline options reuse the exact period start date without extra formatting",async()=>{
 const {localTimestamp}=await ui;
 const projects=[project(10,"Completed",1000),project(11,"Current",2e6,4e6),
   {label:"Fictional without id",start:2000,initial_end:606800,end:1211600}];
 const owner=await render(projects),viewer=await render(projects,2e6,false);
 const expected=projects.map(p=>[
  "Initial week · "+localTimestamp(p.start)+" – "+localTimestamp(p.initial_end),
  "Follow-up · "+localTimestamp(p.initial_end)+" – "+localTimestamp(p.end)
 ]);
 for(const result of [owner,viewer])assert.deepEqual(result.periods,expected);
 assert.equal(owner.dates.get(1000),1,"Completed valid project shares the baseline/start formatter result");
 assert.equal(owner.dates.get(2e6),1,"Active valid project uses its start once");
 assert.equal(owner.dates.get(2000),2,"Missing ID keeps original baseline/period fallback");
 assert.equal(viewer.dates.get(1000),1);assert.equal(viewer.dates.get(2e6),1);assert.equal(viewer.dates.get(2000),1);
});
