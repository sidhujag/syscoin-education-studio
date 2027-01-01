// Detached local display only: no requests, navigation, callback activation or browser layout.
const assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path"),{test}=require("node:test");
const portal=path.join(__dirname,"../portal"),app=fs.readFileSync(path.join(portal,"app.js"),"utf8"),ui=fs.readFileSync(path.join(portal,"ui.js"),"utf8");
const start=app.indexOf("function profileAssignmentMarker("),fallback=app.indexOf("function profileAssignment(task)"),end=app.indexOf("\nfunction memberStatus()",fallback);
const visible=ui.slice(ui.indexOf("export const visibleName="),ui.indexOf("// Reserve complete rendered labels")).replace("export ","");
function fixture(){
 let selected="fictional-member",thread="",owned=true,changes=0,prepares=[];
 class El{
  constructor(tag,data=""){this.tag=tag;this.data=data;this.childNodes=[];this.dataset={};this.hidden=false;}
  get firstChild(){return this.childNodes[0];}get lastChild(){return this.childNodes.at(-1);}
  get textContent(){return this.data+this.childNodes.map(n=>n.textContent).join("");}
  append(...values){for(const value of values){const n=typeof value==="string"?new El("#text",value):value;n.parent=this;this.childNodes.push(n);changes++;}}
  replaceChildren(...values){this.childNodes=[];changes++;this.append(...values);}
  remove(){this.parent.childNodes.splice(this.parent.childNodes.indexOf(this),1);changes++;}
  querySelector(selector){
   if(selector===":scope > [data-assignment-marker]")return this.childNodes.find(n=>"assignmentMarker" in n.dataset);
   if(selector===":scope > button[data-key]")return this.childNodes.find(n=>n.tag==="button"&&n.dataset.key);
   if(selector===":scope > bdi")return this.childNodes.find(n=>n.tag==="bdi");
   throw Error(selector);
  }
 }
 const line=new El("p"),standing=new El("section"),profileWork=new El("button"),node=(tag,_cls,data)=>{const n=new El(tag);if(data!==undefined)n.append(data);return n;},
 $=id=>id==="profile-assignment"?line:standing;
 const make=Function("$","node","profileWork","prepareProfileFieldChange","state",visible+`
 let profileLabels;
 const selected=state.selected,thread=state.thread,owner=state.owner,elapsed=String,fitProfileWork=()=>{},statusText=()=>{},setButtonDestination=()=>{};
 `+app.slice(start>=0?start:fallback,end)+`
 return {assign:profileAssignment,notify:typeof profileAssignmentMarker==="function"?profileAssignmentMarker:()=>{}};`);
 // Reuse the actual source closure; selected/thread are fixed for this synthetic profile.
 const model=make($,node,profileWork,n=>{prepares.push(n);}, {selected,thread,owner:()=>owned});
 function review(title,key,member=selected){standing.replaceChildren();standing.dataset.member=member;standing.hidden=false;
  const button=new El("button");button.dataset.key=key;button.append(node("bdi","",title),node("bdi","",key));standing.append(button);model.notify();}
 function clear(){standing.hidden=true;delete standing.dataset.member;standing.replaceChildren();model.notify();}
 return {...model,line,review,clear,prepares,changes:()=>changes,marker:()=>line.querySelector(":scope > [data-assignment-marker]")};
}
const task=(title="Fictional review",key="peer:32")=>({title,key,active:true,at:100});
for(const order of ["assignment first","review first"])test("Exact same visible title distinct keys · "+order,()=>{
 const f=fixture();if(order==="assignment first"){f.assign(task());f.review("fictional REVIEW","peer:31");}else{f.review("fictional REVIEW","peer:31");f.assign(task());}
 const title=f.line.lastChild,age=f.line.childNodes[0],marker=f.marker();assert.equal(marker?.lastChild.tag,"bdi");assert.equal(marker.lastChild.textContent,"peer:32");
 const before=f.changes();f.assign(task());f.notify();assert.equal(f.changes(),before);assert.equal(f.line.childNodes[0],age);assert.equal(f.line.lastChild,title);assert.equal(f.marker(),marker);
 f.clear();assert.equal(f.marker(),marker);assert.equal(f.line.lastChild,title);assert.equal(f.marker().lastChild.textContent,"peer:32");
});
test("Same exact key, different title or old member keeps the independent current key",()=>{
 const f=fixture();f.assign(task());f.review("Fictional review","peer:32");assert.equal(f.marker().lastChild.textContent,"peer:32");
 f.review("Different title","peer:31");assert.equal(f.marker().lastChild.textContent,"peer:32");
 f.review("Fictional review","peer:31","obsolete-member");assert.equal(f.marker().lastChild.textContent,"peer:32");
});
test("Changing assignment title keeps current key; removing assignment retires it",()=>{
 const f=fixture();f.review("Fictional review","peer:31");f.assign(task());const old=f.marker();assert.ok(old);
 f.assign(task("Different title"));assert.equal(f.marker(),old);assert.equal(f.marker().lastChild.textContent,"peer:32");
 f.assign(task());assert.equal(f.marker()?.lastChild.textContent,"peer:32");f.assign(null);assert.equal(f.marker(),undefined);assert.equal(f.line.childNodes.length,0);
});

test("Authored suffix cannot impersonate key; same title and age key replacement changes only exact key",()=>{
 const f=fixture(),title="Fictional review · peer:31";
 f.review("Fictional review","peer:31");
 f.assign(task(title,"peer:32"));
 const age=f.line.firstChild,body=f.line.lastChild,marker=f.marker();
 assert.ok(marker,"Exact current key must remain independently visible even when authored title imitates a suffix");
 const old=marker.lastChild,keyText=old.firstChild;
 assert.equal(body.textContent,title);assert.equal(old.textContent,"peer:32");assert.equal(old.tag,"bdi");
 assert.equal(f.line.textContent,"Assigned · 100 · peer:32\n"+title);
 f.assign(task(title,"peer:33"));
 assert.equal(f.line.firstChild,age);assert.equal(f.line.lastChild,body);assert.equal(f.marker(),marker);
 assert.equal(marker.lastChild,old);assert.equal(old.firstChild,keyText);assert.equal(keyText.textContent,"peer:33");assert.ok(f.prepares.includes(keyText));
 assert.equal(f.line.textContent,"Assigned · 100 · peer:33\n"+title);
 assert.ok(!f.prepares.includes(body));assert.ok(!f.prepares.includes(age));
 f.clear();assert.equal(f.marker().lastChild.textContent,"peer:33");
 f.assign(null);assert.equal(f.marker(),undefined);assert.equal(f.line.childNodes.length,0);
});

test("Exact current key replacement keeps isolated BDI and its Text; equal read is a no-op",()=>{
 const f=fixture();f.assign(task("Fictional title","peer:32"));
 const age=f.line.firstChild,title=f.line.lastChild,marker=f.marker(),bdi=marker.lastChild,keyText=bdi.firstChild;
 assert.ok(keyText);assert.equal(keyText.textContent,"peer:32");
 const before=f.prepares.length;f.assign(task("Fictional title","peer:32"));assert.equal(f.prepares.length,before);
 f.assign(task("Fictional title","peer:33"));
 assert.equal(f.marker(),marker);assert.equal(marker.lastChild,bdi);assert.equal(bdi.firstChild,keyText);
 assert.equal(keyText.textContent,"peer:33");assert.equal(f.line.firstChild,age);assert.equal(f.line.lastChild,title);
 assert.deepEqual(f.prepares.slice(before),[keyText]);
 f.assign(null);assert.equal(f.marker(),undefined);assert.equal(f.line.childNodes.length,0);
});
