// Inert display projection of fictional activity snapshots; no application boot.
const {test}=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path");
const source=fs.readFileSync(path.join(__dirname,"../portal/app.js"),"utf8");
function extract(start,end){
  const a=source.indexOf(start),b=source.indexOf(end,a);
  assert.ok(a>=0&&b>a);
  return source.slice(a,b);
}
const projection=extract("function hasActivitySignal(","// A repeated report keeps")+
  extract("function reportedActivity(","// The same render projection")+
  extract("function renderWorkingCount(","function render(scrollFocus=")+
  "\nreturn {expireRosterActivity,renderWorkingCount};";
function reader(members){
  const state={now:100,members};
  const elements={alert:{dataset:{}},"working-label":{textContent:""},"working":{textContent:"",title:"",ariaLabel:""}};
  const $=key=>elements[key],text=(key,value)=>{$(key).textContent=String(value)};
  const {expireRosterActivity,renderWorkingCount}=Function("state","owner","$","text",projection)(state,()=>true,$,text);
  const read=()=>{
    const result=renderWorkingCount(),{textContent:count,title,ariaLabel}=elements.working;
    return {caption:elements["working-label"].textContent,count,title,ariaLabel,active:result.activeMembers.length,reported:result.reported};
  };
  const offline=()=>{elements.alert.dataset.offline="true";expireRosterActivity();};
  const recover=members=>{state.members=members;delete elements.alert.dataset.offline;};
  return {read,offline,recover};
}
const reported=state=>({independent:true,working:false,activity_status:{source:"reported",state,expires:180}});
const observed=()=>({independent:true,working:true,live:[{label:"Speaking"}]});
const unknown=()=>({independent:true,working:false,activity_status:{state:"unknown"}});
function expectCurrent(display,caption,active,reported,summary){
  assert.deepEqual(display,{caption,count:String(active),title:summary,
    ariaLabel:summary,active,reported});
}
test("Workspace activity healthy zero distinguishes an unknown member in the summary",()=>{
  expectCurrent(reader([reported("idle"),unknown()]).read(),"Active now",0,0,"0 observed · 0 reported working · 1 idle · 0 waiting · 0 paused · 1 unknown");
});
test("Workspace activity current observed and reported counts remain unchanged",()=>{
  expectCurrent(reader([observed(),reported("working"),reported("waiting")]).read(),"Active or reported working",2,1,
    "1 observed · 1 reported working · 0 idle · 1 waiting · 0 paused · 0 unknown");
});
test("Workspace activity unavailable is not a confirmed zero after observations expire",()=>{
  const r=reader([observed(),reported("working")]);
  expectCurrent(r.read(),"Active or reported working",2,1,"1 observed · 1 reported working · 0 idle · 0 waiting · 0 paused · 0 unknown");
  r.offline();
  assert.deepEqual(r.read(),{caption:"Activity unavailable",count:"–",title:"Activity unavailable",
    ariaLabel:"Activity unavailable",active:0,reported:0});
  r.recover([unknown(),reported("idle")]);
  expectCurrent(r.read(),"Active now",0,0,"0 observed · 0 reported working · 1 idle · 0 waiting · 0 paused · 1 unknown");
});
test("Workspace activity recover from offline to newly observed working",()=>{
  const r=reader([unknown()]);r.offline();
  assert.equal(r.read().count,"–");
  r.recover([observed()]);
  expectCurrent(r.read(),"Active now",1,0,"1 observed · 0 reported working · 0 idle · 0 waiting · 0 paused · 0 unknown");
});

test("Offline workspace with no current activity signals still updates its visible header",()=>{
  // Stop at the activity branch itself, before unrelated strip geometry.
  const end="    }else renderWorkingCount();";
  const block=extract("    if(state&&(operatingRoster()||owner()&&state.members.some(hasActivitySignal))){",end)+end;
  let header=0,full=0;
  Function("state","operatingRoster","owner","hasActivitySignal","render","renderWorkingCount",block)(
    {members:[unknown()]},()=>false,()=>true,()=>false,()=>full++,()=>header++);
  assert.deepEqual({header,full},{header:1,full:0});
});
