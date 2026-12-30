// Actual local mode handler only, inert fictional draft and controls.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict"),{test}=require("node:test");
const source=fs.readFileSync(path.resolve(__dirname,"../portal/groups.js"),"utf8");
const body=source.slice(source.indexOf("  function setMode(value)"),source.indexOf("  function close()"));
const binding=source.match(/  \$\("group-add"\)\.onclick=.*\$\("group-remove"\)\.onclick=.*;/)[0];
function fixture({initial="add",editor=false,open=true,saving=false}={}){
 const controls=new Map(),$=key=>{
   if(!controls.has(key))controls.set(key,{setAttribute:(k,v)=>controls.get(key)[k]=v,append(){},removeAttribute(){}});
   return controls.get(key);
 };
 const dialog={open},search={value:"fiction",focus(){this.focused=true}},selected=new Set(["fiction-1"]),expanded=new Set(["fiction-2"]);
 let mode=initial,editingState=editor,pending={fiction:true},draws=0,clears=0,changes=[];
 const editing=()=>editingState,switchPanel=v=>{editingState=v},clearPeople=()=>{clears++},text=(id,value)=>changes.push([id,value]),list=()=>{draws++};
 const activate=eval(body+"\n"+binding+"\nsetMode");
 const draft=()=>({mode,search:search.value,selected:[...selected],expanded:[...expanded],pending:!!pending,draws,clears,focused:!!search.focused,editing:editingState,changes});
 return {draft,press:value=>$("group-"+value).onclick(),reopen:value=>{dialog.open=false;activate(value);}};
}
const reset=v=>({mode:v,search:"",selected:[],expanded:[],pending:false,draws:1,clears:0,focused:false,editing:false,
 changes:[["group-notice",""],["group-save",v==="add"?"Add":"Remove"]]});
for(const initial of ["add","remove"]){
 const next=initial==="add"?"remove":"add";
 test("already pressed "+initial+" preserves unsubmitted draft",()=>{
  const f=fixture({initial}),before=f.draft();f.press(initial);assert.deepEqual(f.draft(),before);
 });
 test("actual switch resets draft from "+initial,()=>{
  const f=fixture({initial});f.press(next);assert.deepEqual(f.draft(),reset(next));
 });
 test("reopening initializes even when mode remains "+initial,()=>{
  const f=fixture({initial});f.reopen(initial);assert.deepEqual(f.draft(),reset(initial));
 });
 test("return from People to prior "+initial+" preserves draft and focuses search",()=>{
  const f=fixture({initial,editor:true}),before=f.draft();f.press(initial);
  assert.deepEqual(f.draft(),{...before,editing:false,clears:1,focused:true});
 });
 test("People to different "+next+" still resets",()=>{
  const f=fixture({initial,editor:true});f.press(next);assert.deepEqual(f.draft(),{...reset(next),clears:1});
 });
 test("busy mode change remains ignored from "+initial,()=>{
  const f=fixture({initial,saving:true}),before=f.draft();f.press(next);assert.deepEqual(f.draft(),before);
 });
}
