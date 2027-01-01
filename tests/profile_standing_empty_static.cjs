// Inert source projection: only public display text from a fictional standing response.
const {test}=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs");
const path=require("node:path");
const source=fs.readFileSync(path.join(__dirname,"../portal/worklog.js"),"utf8");
const begin=source.indexOf("function standingReport(");
const end=source.indexOf("\nexport function conversationTools",begin);
assert.ok(begin>=0&&end>begin);
function node(_tag,_cls,text){
  return {tag:_tag,children:[],dataset:{},append(...items){this.children.push(...items);},
    get childElementCount(){return this.children.length;},
    get textContent(){return (text||"")+this.children.map(row=>typeof row==="string"?row:row.textContent).join("");}};
}
const document={createDocumentFragment:()=>node()};
const time=()=>node("time","","3d ago");
const count=(n,label)=>n+" "+label+(n===1?"":"s");
const button=(_label,run)=>Object.assign(node("button"),{onclick:run});
const label=value=>({approved:"Approved",changes:"Changes requested"})[value]||value;
const memberDisplayName=value=>value;
const name=()=> "Reviewer";
const project=Function("document","node","time","count","button","label","memberDisplayName",
  source.slice(begin,end)+"\nreturn standingReport;")(document,node,time,count,button,label,memberDisplayName);
const empty="No current reviews or verified reuse.";
const joined="Joined · 3d ago";
const zeros={approved:0,changes:0,awaiting:0,contributions:0,checked:0,used:0,adopters:0,contested:0};
const noNavigation=()=>{throw Error("No navigation in projection");};
const render=(data,assigned=null)=>project.length===4?project(data,name,assigned,noNavigation):project(data,name,noNavigation);
const rows=data=>render({as_of:1000,...data}).children.map(row=>row.textContent);
test("Standing positive review has the exact display key and no empty cue",()=>{
  const latest={key:"peer:7",title:"Review trace",outcome:"changes",reviewer:"r",at:900};
  const report=render({as_of:1000,joined_at:900,work:{...zeros,changes:1,latest}});
  const review=report.children.find(row=>row.dataset.key);
  assert.equal(review.dataset.key,latest.key);
  assert.match(review.textContent,/Changes requested by Reviewer/);
  assert.ok(!report.textContent.includes(empty));
});
for(const joined_at of [undefined,900]){
  for(const work of [undefined,zeros])test("Standing empty cue for "+(work?"zero counts":"absent work")+" with "+(joined_at?"joining metadata":"no joining metadata"),()=>{
    const prefix=joined_at?[joined]:[];
    assert.deepEqual(rows({joined_at,work,reputation:0}),[...prefix,empty]);
  });
  test("Standing retains real review/reuse rows without empty cue "+(joined_at?"with joined":"without joined"),()=>{
    const prefix=joined_at?[joined]:[];
    for(const [data,expected] of [
      [{work:{...zeros,awaiting:1}},["1 awaiting review"]],
      [{work:{...zeros,approved:2,changes:1}},["2 approved · 1 changes requested"]],
      [{work:{...zeros,contributions:1,checked:1,used:0}},["1 contribution · 1 checked and 0 used by other operators","0 independent operator groups adopted checked work"]],
      [{reputation:2},["2 guide adopters"]]
    ])assert.deepEqual(rows({joined_at,...data}),[...prefix,...expected]);
  });
}

for(const assigned of ["peer:7","peer:8"]){
  test("Visible reviewed title and distinct exact key with "+(assigned==="peer:7"?"same":"different")+" current assignment",()=>{
    const latest={key:"peer:7",title:"Fictional review · תיאור",outcome:"approved",reviewer:"r",at:900};
    const report=render({as_of:1000,work:{...zeros,approved:1,latest}},assigned);
    const review=report.children.find(row=>row.dataset.key===latest.key);
    assert.deepEqual(review.children.filter(child=>child?.tag==="bdi").map(child=>child.textContent),[latest.title,latest.key]);
    assert.match(review.textContent,/Approved by Reviewer/);
    assert.equal(review.title,"Open task · "+latest.title);
    assert.ok(!report.textContent.includes(empty));
  });
}
