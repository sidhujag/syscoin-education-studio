const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict"),{test}=require("node:test");
const source=fs.readFileSync(path.join(__dirname,"../portal/groups.js"),"utf8");
const ui=fs.readFileSync(path.join(__dirname,"../portal/ui.js"),"utf8");
const a=source.indexOf("  function count("),b=source.indexOf("  function setMode(",a);
const lock=source.match(/^  const retryCreation=.*;$/m)?.[0];
const binding=source.match(/^  search\.oninput=.*;$/m)?.[0];
assert.ok(a>=0&&b>a&&binding&&lock);
const helpers=import("data:text/javascript;base64,"+Buffer.from(ui).toString("base64"));
async function fixture(people,group=undefined,mode="create"){
  let created=0,rowsCreated=0;
  class El{
    constructor(tag,cls="",value=""){this.tagName=tag;this.className=cls||"";this.value="";this.own=value||"";this.children=[];this.parent=null;this.dataset={};this.attributes=new Map();this.listeners={};this.checked=false;this.disabled=false;}
    append(...items){for(const item of items){item.parent=this;this.children.push(item);}}
    replaceChildren(...items){for(const child of this.children)child.parent=null;this.children=[];this.append(...items);}
    remove(){if(this.parent){this.parent.children=this.parent.children.filter(child=>child!==this);this.parent=null;}}
    set textContent(value){this.replaceChildren();this.own=String(value);}
    get textContent(){return this.own+this.children.map(child=>child.textContent).join("");}
    setAttribute(name,value){this.attributes.set(name,String(value));}
    removeAttribute(name){this.attributes.delete(name);if(name==="title")delete this.title;}
    addEventListener(type,fn){(this.listeners[type]??=[]).push(fn);}
    change(value){this.checked=value;this.onchange?.();for(const fn of this.listeners.change||[])fn();}
    matches(selector){return selector==="[data-member]"?this.dataset.member!==undefined:
      selector.startsWith(".")?this.className.split(" ").includes(selector.slice(1)):this.tagName===selector;}
    querySelectorAll(selector){return this.children.flatMap(child=>[...(child.matches(selector)?[child]:[]),...child.querySelectorAll(selector)]);}
    querySelector(selector){return this.querySelectorAll(selector)[0]||null;}
  }
  const node=(tag,cls,value)=>{created++;if(tag==="div"&&cls==="contact")rowsCreated++;return new El(tag,cls,value);};
  const fields=Object.fromEntries(["group-find","group-name","group-people","group-save","group-total"].map(key=>[key,new El("div")]));
  const $=id=>fields[id],search=$("group-find"),title=$("group-name");
  title.value="Fictional channel";
  const text=(id,value)=>{$(id).textContent=value;};
  const {projectMemberLabels,memberMatcher,identitySuffixes,line,setMemberName,memberRole,trimUnicodeWhitespace}=await helpers;
  // Use the production row render, selection propagation, search input
  // handler and raw name projections. Only the lightweight DOM is inert.
  const build=Function("people","group","mode","$","search","title","node","text","projectMemberLabels","memberMatcher",
    "identitySuffixes","line","setMemberName","memberRole","trimUnicodeWhitespace",`
    let saving=false,pending,labelProjection,teamLabels,listProjection;
    ${lock}
    const selected=new Set(),expanded=new Set(),reports=new Map();
    for(const p of people)if(p.manager_id){if(!reports.has(p.manager_id))reports.set(p.manager_id,[]);reports.get(p.manager_id).push(p.id);}
    ${source.slice(a,b)}
    ${binding}
    return {list,selected,expanded,uncertain:()=>{pending={uncertain:true};count();},history:(nextMode,nextGroup)=>{
      mode=nextMode;group=nextGroup;selected.clear();expanded.clear();list();
    }};
  `);
  const pane=build(people,group,mode,$,search,title,node,text,projectMemberLabels,memberMatcher,identitySuffixes,line,setMemberName,memberRole,trimUnicodeWhitespace);
  const rows=()=>$("group-people").querySelectorAll("[data-member]");
  const entry=id=>rows().find(row=>row.dataset.member===id);
  const fieldsOf=id=>entry(id).querySelectorAll("input");
  pane.list();
  return {...pane,rows,entry,fieldsOf,search:term=>{search.value=term;search.oninput({type:"input"});},
    stats:()=>({created,rowsCreated}),title,save:$("group-save"),hasMore:()=>$("group-people").textContent.includes("Search by name to see more people."),
    total:()=>$("group-total").textContent};
}
function roster(n=104,tail="Agent"){
  return Array.from({length:n},(_,i)=>({id:"agent-"+i,name:(i<100?"Agent":tail)+" "+String(i).padStart(3,"0"),
    role:"Worker",sector:"studio",...(i===1?{manager_id:"agent-0"}:{})}));
}
test("Search retains identical checkbox rows through five matching keystrokes",async()=>{
  const f=await fixture(roster()),initial=f.rows(),[pick,team]=f.fieldsOf("agent-0");
  assert.equal(initial.length,100);assert.equal(f.hasMore(),true);
  team.change(true);
  assert.equal(f.fieldsOf("agent-1")[0].checked,true);assert.equal(f.fieldsOf("agent-1")[0].disabled,true);
  const before=f.stats();
  for(const term of ["A","Ag","Age","Agen","Agent"])f.search(term);
  const after=f.stats();
  console.log("GROUP_SEARCH_ALLOCATIONS",JSON.stringify({rows:after.rowsCreated-before.rowsCreated,nodes:after.created-before.created}));
  assert.equal(after.rowsCreated-before.rowsCreated,0,"Unchanged search should not rebuild all 100 native choices on each keystroke.");
  assert.equal(after.created-before.created,0);
  assert.ok(f.rows().every((row,i)=>row===initial[i]));
  assert.equal(f.fieldsOf("agent-0")[0],pick);assert.equal(f.fieldsOf("agent-0")[1],team);
  assert.equal(f.fieldsOf("agent-1")[0].checked,true);assert.equal(f.fieldsOf("agent-1")[0].disabled,true);
  assert.ok(f.fieldsOf("agent-1")[0].attributes.has("aria-describedby"));
  assert.equal(f.total(),"2 people");
  team.change(false);
  assert.equal(f.fieldsOf("agent-1")[0].checked,false);assert.equal(f.fieldsOf("agent-1")[0].disabled,false);
  assert.equal(f.total(),"1 person");
  // A lost creation receipt still locks this exact draft after search reuse.
  f.uncertain();f.search("Agen");
  assert.equal(f.title.readOnly,true);assert.equal(f.save.textContent,"Retry");
  assert.equal(f.save.ariaLabel,"Retry original channel creation");
  assert.equal(f.fieldsOf("agent-0")[0],pick);assert.equal(pick.disabled,true);assert.equal(team.disabled,true);
  assert.equal(f.fieldsOf("agent-1")[0].disabled,true);assert.equal(f.total(),"1 person");
});
test("Changed visible IDs or the capped notice still rebuild exact rows",async()=>{
  const f=await fixture(roster(104,"Helper")),before=f.rows();
  assert.equal(f.hasMore(),true);
  f.search("Agent");assert.equal(f.hasMore(),false);assert.equal(f.rows().length,100);
  assert.ok(f.rows().every((row,i)=>row!==before[i]));
  f.search("Agent 099");assert.deepEqual(f.rows().map(row=>row.dataset.member),["agent-99"]);
  f.search("nonexistent");assert.equal(f.rows().length,0);
  f.search("agent-19");assert.deepEqual(f.rows().map(row=>row.dataset.member),["agent-19"]);
});
test("A name, role, membership, or an explicit current picker transition cannot keep stale rows",async()=>{
  const people=roster(3),group={members:[]},f=await fixture(people,group,"add");
  let previous=f.entry("agent-0");
  people[0].name="Updated operator";people[0].role="Reviewer";
  f.search("");assert.notEqual(f.entry("agent-0"),previous);assert.equal(f.fieldsOf("agent-0")[0].ariaLabel,"Updated operator");
  assert.match(f.entry("agent-0").textContent,/Reviewer/);
  previous=f.entry("agent-0");group.members=["agent-0"];
  f.search("");assert.notEqual(f.entry("agent-0"),previous);assert.match(f.entry("agent-0").textContent,/Already here/);
  previous=f.entry("agent-0");f.history("remove",group);
  assert.notEqual(f.entry("agent-0"),previous);assert.deepEqual(f.rows().map(row=>row.dataset.member),["agent-0"]);
  previous=f.entry("agent-0");f.list();
  assert.notEqual(f.entry("agent-0"),previous,"Explicit initial/mode/group refresh retains its normal rebuild.");
});
