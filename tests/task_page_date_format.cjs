const {test}=require("node:test"),assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path");
const source=fs.readFileSync(path.join(__dirname,"../portal/worklog.js"),"utf8");
function extract(start,end){
  const a=source.indexOf(start),b=source.indexOf(end,a+start.length);
  assert.ok(a>=0&&b>a,start);
  return source.slice(a,b);
}
// Run the exact clock-producing functions and the changed-page dispatch.
// Non-clock UI functions are inert stand-ins; no requests or actions occur.
const fragments=[
  extract("function visibleTaskTitle(","const workLabels="),
  extract("const taskDateOptions=","function query("),
  extract("  function title(card,","  function status(card)"),
  extract("  function list(box,","  function sectionHeading("),
  extract("  function currentProgress(","  function discussionTitle(")
].join("\n");
const dispatch=extract('let box=node("div","task-page");',"const top=root.scrollTop");
class Element{
  constructor(tag,value){this.tagName=tag;this.textContent=value??"";this.dataset={};this.children=[];this.classList={add(){}};}
  append(...children){this.children.push(...children);}
  before(){}
  replaceChildren(...children){this.children=children;}
  querySelector(selector){assert.equal(selector,".task-refresh");return new Element("button");}
  querySelectorAll(){return [];}
}
function build(Intl,team,authoredDisplayName){
  return Function("Intl","Node","deps",`
    const {node,document,facts,types,workState,team,display,label,heading,memberFacts,
      identitySuffixes,line,button,status,paginator,sectionHeading,discussionTitle,citation,
      operatorGroupEvidence,selection,member,responsibleMembers,controls,pathIcon,authoredDisplayName}=deps;
    ${fragments}
    let page,clockFormat;
    return function render(data,nextPage){
      page=nextPage;
      const {now:observed}=data,m=null,contacts=null;
      ${dispatch}
      return box;
    };
  `)(Intl,Element,{...deps,team,authoredDisplayName});
}
let timestamps=[];
const node=(tag,cls,value)=>{const e=new Element(tag,value);if(tag==="time")timestamps.push(e);return e;};
const deps={node,document:{createDocumentFragment:()=>new Element("fragment")},
  facts:rows=>{const e=new Element("dl");e.append(...rows.flat());return e;},
  types:{peer:"Shared task"},workState:card=>card.work_state,team:true,display:(names,id)=>names[id]||id,
  label:value=>value,heading:()=>new Element("nav"),memberFacts:()=>[],identitySuffixes:()=>new Map(),
  line:(...parts)=>parts.filter(Boolean).join(" · "),button:()=>new Element("button"),
  status:()=>new Element("span"),paginator(){},sectionHeading(){},discussionTitle:m=>m.title,
  citation:()=>null,operatorGroupEvidence:()=>"",selection:null,member:null,responsibleMembers:()=>[],
  controls(){},pathIcon:()=>new Element("svg")};
const options={month:"short",day:"numeric",year:"numeric"};
const expected=(at,now)=>{
  const date=new Date(at*1000),s=Math.max(0,now-at);
  return s<60?"Just now":s<3600?Math.floor(s/60)+"m ago":s<86400?Math.floor(s/3600)+"h ago":
    s<604800?Math.floor(s/86400)+"d ago":date.toLocaleDateString(undefined,options);
};
function expectedTime(at,now){
  const date=new Date(at*1000);
  return [at,expected(at,now),date.toLocaleString(),date.toISOString()];
}
const now=Date.UTC(2026,11,30,3,4)/1000;
function listData(ages){
  return {now,member:"",search:"q",names:{},items:ages.map((age,i)=>({
    key:"peer:"+(i+1),title:"Task "+i,updated:now-age
  }))};
}
function detailData(ages){
  const old=now-ages[0],commitments=ages.map((age,i)=>({
    member:"agent"+i,state:"working",at:now-age,progress:{next_action:"Continue "+i},
    progress_source:{id:i+100,at:now-age-3}
  }));
  const card={key:"peer:1",title:"Shared task",updated:old,state:"working",work_state:"working"};
  return {now,card,names:{},summary:"Description",expected:"Result",commitments,
    current:{reporter:"new-agent",reported_at:old-7,blocker:"Need input"},
    events:[{actor:"owner",at:old-13,kind:"update"},{actor:"owner",at:old-17,kind:"update"}],
    links:{items:[{id:1,thread:"group:1",title:"Room",member_id:"owner",created_at:old-11,body:"Note"}]},
    outputs:[]};
}
function expectedDetail(data){
  const {card,commitments,current,links,events}=data;
  return [card.updated,current.reported_at,
    ...[...commitments].sort((a,b)=>b.progress_source.at-a.progress_source.at).map(c=>c.progress_source.at),
    ...links.items.map(m=>m.created_at),...commitments.flatMap(c=>[c.at,c.progress_source.at]),...events.map(e=>e.at)];
}
test("Actual changed task pages share a lazy local date formatter across every rendered timestamp",async()=>{
  const {authoredDisplayName}=await import("../portal/ui.js");
  let constructions=0,clocks=0,nativeFallbacks=0;
  const Native=Intl.DateTimeFormat,original=Date.prototype.toLocaleDateString;
  const instrumented={DateTimeFormat:function(...args){if(args[1]?.hour)clocks++;else constructions++;return new Native(...args);}};
  const render=build(instrumented,true,authoredDisplayName),renderRail=build(instrumented,false,authoredDisplayName);
  const priorZone=process.env.TZ;
  const ages=[0,59,60,3599,3600,86399,86400,604799,604800,...Array.from({length:31},(_,i)=>86400*(8+i))];
  const oldDetail=detailData([...Array.from({length:36},(_,i)=>86400*(8+i)),
    now-Date.UTC(2026,2,8,4,59)/1000,now-Date.UTC(2026,2,8,7,1)/1000,
    now-Date.UTC(2026,10,1,4,59)/1000,now-Date.UTC(2026,10,1,6,1)/1000]);
  const recentDetail=detailData([60,120,180]);
  const recent=listData(ages.slice(0,8)),mixed=listData(ages.slice(0,16));
  const titled=listData(ages.slice(0,16));
  Object.assign(titled.items[0],{key:"case:1",title:"\u200b"});
  Object.assign(titled.items[1],{key:"project:2",title:"Release notes"});
  const draw=(data,page,wanted,wantConstructs,renderPage=render)=>{
    const exact=wanted.map(at=>expectedTime(at,data.now)),before=constructions,oldClock=clocks,oldPath=nativeFallbacks;
    timestamps=[];
    Date.prototype.toLocaleDateString=function(...args){nativeFallbacks++;return original.apply(this,args);};
    try{renderPage(data,page);}finally{Date.prototype.toLocaleDateString=original;}
    assert.deepEqual(timestamps.map(t=>[t.dataset.taskTime,t.textContent,t.title,t.dateTime]),exact);
    assert.deepEqual({formatters:constructions-before,clocks:clocks-oldClock,oldPath:nativeFallbacks-oldPath},
      {formatters:wantConstructs,clocks:1,oldPath:0});
  };
  try{
    // Fresh render captures the current local date in each zone.
    for(const zone of ["UTC","America/New_York","Pacific/Auckland","Asia/Kathmandu"]){
      process.env.TZ=zone;
      draw(oldDetail,{item:"peer:1"},expectedDetail(oldDetail),1);
      draw(oldDetail,{item:"peer:1"},expectedDetail(oldDetail),1,renderRail);
      draw(recent,{filter:"",search:"q",path:[]},recent.items.map(c=>c.updated),0);
      draw(recentDetail,{item:"peer:1"},expectedDetail(recentDetail),0);
      draw(mixed,{filter:"",search:"q",path:[]},mixed.items.map(c=>c.updated),1);
      draw(titled,{filter:"",search:"q",path:[]},titled.items.map(c=>c.updated),1);
      // A second actual render, with the same values, gets its own locale context.
      draw(oldDetail,{item:"peer:1"},expectedDetail(oldDetail),1);
    }
  }finally{Date.prototype.toLocaleDateString=original;if(priorZone==null)delete process.env.TZ;else process.env.TZ=priorZone;}
});
