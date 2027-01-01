// Pure model of actual viewer row reconciliation and exact guard scheduling.
// The guard's native Text reconstruction is independently covered by the
// shared passage model and native fixture. No browser/runtime/actions.
const {test}=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const app=fs.readFileSync(path.join(__dirname,"../portal/app.js"),"utf8");
const start=app.indexOf("function sharedAge("),end=app.indexOf("function sharedRows(",start);
const raw=app.slice(start,end);
const first=raw.indexOf("function viewerSharedReadingGuard("),last=raw.indexOf("// The public viewer rows",first);
const next=raw.indexOf("function captureSharedReading(",first);
const source=raw.slice(0,first)+raw.slice(next<0?last:next);
function fixture(backward){
 const body={},document={body,activeElement:body},outside={},queries=[],settled=[],restored=[];
 let selected=null,copy="",direction=backward?"backward":"forward",viewValue="activity";
 const shared={hidden:false,contains:x=>x===timeline||x===jobs},detail={open:false};
 const focusedBlur=row=>{
  if(document.activeElement===row){document.activeElement=body;copy="";}
 };
 function list(id){
  return {id,children:[],visible:true,get childElementCount(){return this.children.length},
   getClientRects(){return this.visible?[{}]:[]},
   insertBefore(row,before){
    if(row.parentElement){focusedBlur(row);row.parentElement.children.splice(row.parentElement.children.indexOf(row),1);}
    const at=before?this.children.indexOf(before):this.children.length;
    this.children.splice(at,0,row);row.parentElement=this;
   },
   replaceChildren(...rows){for(const row of this.children.slice())row.remove();for(const row of rows)this.insertBefore(row,null);}
  };
 }
 const timeline=list("timeline"),jobs=list("jobs");
 function row(key,title,age){
  return {key,title,parentElement:null,lastElementChild:{firstChild:{data:age}},
   remove(){focusedBlur(this);const parent=this.parentElement;parent.children.splice(parent.children.indexOf(this),1);this.parentElement=null;}};
 }
 const $=id=>({timeline,jobs,"shared-activity":shared,detail}[id]);
 // Capture spy represents the exact-passage guard boundary. Preserve only
 // the sampled still-current list title and native direction. A changed
 // title, retired node or newer selection must not be restored.
 function capture(list){
  queries.push(list.id);
  if(selected?.parentElement!==list||!copy)return;
  const old=selected,title=old.title,before=copy,dir=direction;
  return ()=>{
   settled.push(list.id);
   if(old.parentElement!==list||old.title!==title){copy="";return;}
   return ()=>{
    if(copy&&selected!==old)return;
    if(old.parentElement===list&&old.title===title){copy=before;selected=old;direction=dir;restored.push(list.id);}
   };
  };
 }
 const make=Function("document","$","node","listRow","sharedRowMark","elapsed","viewerSharedReadingGuard","viewRef",`
 const sharedRowsRendered=new Map(),viewerSharedMarks=new WeakMap(),ownerSharedMarks=new WeakMap();
 let view=viewRef();
 ${source}
 return {draw:viewerSharedRows,create:()=>typeof settleSharedReading==="function"?new Map():[],
  settle:r=>{if(typeof settleSharedReading==="function")settleSharedReading(r);},
  refocus:()=>{view=viewRef();}};
 `);
 const impl=make(document,$,(_t,_c,title)=>row("empty",title,""),(key,p,title,age)=>row(key,title,String(age)),([key,p,title])=>JSON.stringify([key,p,title]),String,capture,()=>viewValue);
 const events=[["event:1","ana","Reported progress",1],["event:2","kai","Added work",2]],
 jobsData=[["project:5","kai","Project #5 · in review",3],["case:5","ana","Case #5 · checking",4]];
 function draw(e=events,j=jobsData,focusRepair=null,newer=false){
  const repairs=impl.create();
  impl.draw("timeline",e,"No updates",repairs);impl.draw("jobs",j,"No projects",repairs);
  impl.settle(repairs);
  if(focusRepair)document.activeElement=focusRepair;
  if(newer){selected=outside;copy="New outside";direction="forward";}
  repairs.forEach(repair=>repair?.());
 }
 draw();queries.length=0;settled.length=0;restored.length=0;
 const held=jobs.children[1],original=timeline.children[0];
 document.activeElement=held;selected=original;copy="Reported"; 
 return {timeline,jobs,held,original,events,jobsData,queries,settled,restored,draw,values:()=>[copy,direction,selected],body,
  external(){selected=outside;copy="External";},hide(){timeline.visible=false;},otherView(){viewValue="team";impl.refocus();}};
}
for(const backward of [false,true])for(const mode of ["focused row moves","focused row removed","changed peer before handoff","equal","changed sibling without handoff","hidden peer","external selection","newer external"])test("Viewer actual reconciliation peer selection scheduling model "+backward+" "+mode,()=>{
 const f=fixture(backward),original=f.values(),reorder=[f.jobsData[1],f.jobsData[0]],newEvents=[["event:1","ana","Changed activity",1],f.events[1]];
 if(mode==="equal"){f.draw();assert.deepEqual(f.queries,[]);assert.deepEqual(f.values(),original);return;}
 if(mode==="changed sibling without handoff"){f.draw(f.events,[["project:5","kai","Changed current Project #5",3],f.jobsData[1]]);assert.deepEqual(f.queries,["jobs"]);assert.deepEqual(f.values(),original);return;}
 if(mode==="hidden peer")f.hide();
 if(mode==="external selection")f.external();
 f.draw(mode==="changed peer before handoff"?newEvents:f.events,mode==="focused row removed"?[f.jobsData[0]]:reorder,mode==="focused row removed"?f.body:f.held,mode==="newer external");
 if(mode==="focused row moves"||mode==="focused row removed"){
   assert.deepEqual(f.values(),original);assert.deepEqual(f.queries,["jobs","timeline"]);assert.deepEqual(f.restored,["timeline"]);
 }else if(mode==="changed peer before handoff"){assert.equal(f.values()[0],"");assert.deepEqual(f.queries,["timeline","jobs"]);assert.deepEqual(f.restored,[]);}
 else if(mode==="hidden peer"){assert.deepEqual(f.queries,["jobs"]);assert.equal(f.values()[0],"");assert.deepEqual(f.restored,[]);}
 else if(mode==="external selection"){assert.deepEqual(f.restored,[]);assert.equal(f.values()[0],"");}
 else {assert.equal(f.values()[0],"New outside");assert.deepEqual(f.restored,[]);}
});
