// Pure exact source comparison, fictional labels/values and detached element model only.
const fs=require('node:fs'),path=require('node:path'),a=require('node:assert/strict'),{test}=require('node:test');
const source=fs.readFileSync(process.env.STUDIO_LEARNING_PARENT||path.join(__dirname,'../portal/learning.js'),'utf8'),uiSource=fs.readFileSync(path.join(__dirname,'../portal/ui.js'),'utf8');
const between=(s,x,y)=>{const i=s.indexOf(x),j=s.indexOf(y,i);a.ok(i>=0&&j>i,[x,y]);return s.slice(i,j)};
let creates=0,serializations=0;
class El{
 constructor(tag){this.tagName=tag;this.children=[];this.className='';this._text='';creates++;this.classList={add:name=>this.className+=(this.className?' ':'')+name};}
 set textContent(v){this._text=String(v);this.children=[];}
 get textContent(){return this._text+this.children.map(c=>c instanceof El?c.textContent:String(c)).join('')}
 append(...nodes){this.children.push(...nodes)}
 get childElementCount(){return this.children.filter(c=>c instanceof El).length}
 get outerHTML(){serializations++;return '<'+this.tagName+' class='+JSON.stringify(this.className)+'>'+this._text+this.children.map(c=>c instanceof El?c.outerHTML:String(c)).join('')+'</'+this.tagName+'>'}
}
globalThis.document={createElement:tag=>new El(tag),addEventListener(){}};globalThis.Node=El;
async function build(s){
 const ui=await import('data:text/javascript;base64,'+Buffer.from(uiSource).toString('base64'));
 const helpers=between(s,'export function dollars(','function quantityFormatter(').replace(/^export /gm,'');
 const reports=between(s,'function progressProjection(','function staticReport(');
 return Function('node','facts','waitTime','date','identitySuffixes',helpers+'\n'+reports+'\nreturn {objectiveReport,costReport,reportPlan,reportKeys};')(ui.node,ui.facts,ui.waitTime,ui.localTimestamp,ui.identitySuffixes);
}
function fixture(n){
 const people=new Map(Array.from({length:20},(_,i)=>['m'+i,{name:'Example '+i}]));
 const data={scope:'synthetic-scope',studies:[],outcomes:[],objectives:Array.from({length:n},(_,i)=>({objective:'fiction-'+i,current:i===0,attempts:i+1,failed:0,pending:0,charges:1,reported_micros:123+i,unknown:0,held_micros:0,outcomes:1,per_outcome_micros:123+i,inputs:10,outputs:20,seconds:0,missing_usage:0,kinds:{studies:1,ordinary:2}})),
  confirmed_usage:Array.from({length:20},(_,i)=>({usage_ref:'ref-'+i,cost_micros:123,member:'m'+i,started:1700000000+i,objective:'fiction-'+i})),unpriced:[],unpriced_studies:[]};
 return {data,people};
}
function metrics(api,data,people){
 const initial=api.objectiveReport(data,people),body={children:[initial]};const key=api.reportKeys.get(initial);creates=serializations=0;
 for(let i=0;i<3;i++){const plan=api.reportPlan(body,structuredClone(data),new Map(people));a.ok(plan.same&&plan.rows[0]===initial);a.equal(api.reportKeys.get(plan.objective),key)}
 return {creates,serializations,key};
}
test('Unchanged read-only objective reports allocate no detached nodes',async()=>{
 const next=await build(source);
 for(const n of [1,20,100,300]){const {data,people}=fixture(n),q=metrics(next,data,people);console.log('OBJECTIVE_REUSE',n,q.creates,q.serializations);a.equal(q.creates,0);a.equal(q.serializations,0)}
});
test('Objective reuse preserves exact rendered mutations, locality and editor exclusions',async()=>{
 const parent=await build(source),next=await build(source);
 const {data,people}=fixture(20);const initial=next.objectiveReport(data,people),body={children:[initial]},k=next.reportKeys.get(initial);
 for(const [name,change] of [['cost',d=>d.objectives[1].reported_micros++],['objective order',d=>d.objectives.reverse()],['receipt date',d=>d.confirmed_usage[0].started+=86400],['receipt ref',d=>d.confirmed_usage[0].usage_ref+='-new'],['receipt name',(d,p)=>p.set('m0',{name:'Changed example'})]]){
  const d=structuredClone(data),p=new Map(people);change(d,p);creates=0;const old=parent.reportPlan({children:[parent.objectiveReport(data,people)]},d,p),plan=next.reportPlan(body,d,p);a.ok(creates>0&&!plan.same&&plan.rows[0]==null&&plan.objective!==initial,name);a.equal(next.reportKeys.get(plan.objective),parent.reportKeys.get(old.objective),name);a.notEqual(next.reportKeys.get(plan.objective),k,name);
 }
 // Extra raw fields or a new scope can change the conservative input key
 // without changing the rendered report. Keep the same node and update key.
 const extra=structuredClone(data);extra.objectives[0].unused='ignored';creates=0;let plan=next.reportPlan(body,extra,people);a.ok(creates>0&&plan.same&&plan.rows[0]===initial);creates=0;plan=next.reportPlan(body,extra,people);a.equal(creates,0);a.ok(plan.same&&plan.rows[0]===initial);
 const scope=structuredClone(extra);scope.scope='synthetic-new';creates=0;plan=next.reportPlan(body,scope,people);a.ok(creates>0&&plan.same&&plan.rows[0]===initial);creates=0;plan=next.reportPlan(body,scope,people);a.equal(creates,0);
 for(const field of ['unpriced','unpriced_studies']){const unavailable=structuredClone(data);unavailable[field]=[field==='unpriced'?{usage_ref:'fictional'}:17];a.equal(next.objectiveReport(unavailable,people),null);a.equal(next.reportPlan(body,unavailable,people).objective,null);}
 const former=process.env.TZ;try{process.env.TZ='UTC';const old=next.objectiveReport(data,people);process.env.TZ='Pacific/Honolulu';creates=0;const plan=next.reportPlan({children:[old]},data,people);a.ok(creates>0&&!plan.same&&plan.objective!==old);a.equal(next.reportKeys.get(plan.objective),parent.reportKeys.get(parent.objectiveReport(data,people)))}finally{if(former===undefined)delete process.env.TZ;else process.env.TZ=former}
});
test('Common input cache keeps cost and objective singleton identities disjoint',async()=>{
 const api=await build(source),{data,people}=fixture(20);
 const row={attempts:1,outcomes:1,failed:0,pending:0,unknown:0,reported_micros:123,charges:1,inputs:10,outputs:20,per_outcome_micros:123};
 data.costs={tasks:{...row,members:[{...row,member:'m0'}]}};
 const objective=api.objectiveReport(data,people),cost=api.costReport(data,people),body={children:[objective,cost]};
 creates=serializations=0;let plan=api.reportPlan(body,structuredClone(data),new Map(people));
 a.ok(plan.same&&plan.objective===objective&&plan.cost===cost);a.deepEqual(plan.rows,[objective,cost]);a.equal(creates,0);a.equal(serializations,0);
 const changedObjective=structuredClone(data);changedObjective.objectives[0].reported_micros++;
 plan=api.reportPlan(body,changedObjective,people);a.ok(plan.objective!==objective&&plan.cost===cost);a.deepEqual(plan.rows,[null,cost]);
 const changedCost=structuredClone(data);changedCost.costs.tasks.reported_micros++;
 plan=api.reportPlan(body,changedCost,people);a.ok(plan.objective===objective&&plan.cost!==cost);a.deepEqual(plan.rows,[objective,null]);
});
