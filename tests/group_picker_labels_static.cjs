const {test}=require("node:test");
const assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const read=name=>fs.readFileSync(path.join(__dirname,"../portal",name+".js"),"utf8");
const source=read("groups"),ui=import("data:text/javascript;base64,"+Buffer.from(read("ui")).toString("base64"));
function section(from,to){
  const start=source.indexOf(from),end=source.indexOf(to,start);
  assert.ok(start>=0&&end>start,from);
  return source.slice(start,end);
}
const list=section("  function list(","  function setMode(");
const open=section("  function open(","  search.oninput=");
const close=section("  function close(","  function open(");
assert.ok(list.includes("peopleShown.slice(0,100)")&&list.includes("memberMatcher(term)"));
const resetOpen=open.match(/people=state\(\)\.members;(?:labelProjection=undefined;)?/)[0];
const resetClose=close.match(/people=\[\];(?:labelProjection=undefined;)?/)[0];
function fixture(helpers,rows,group,reports){
  // Pure list rendering only: inert leaf nodes never invoke handlers.
  let projections=0;
  const root={rows:[],replaceChildren(...children){this.rows=children;}};
  class Element{
    constructor(value=""){this.textContent=value;this.children=[];this.dataset={};}
    append(...nodes){this.children.push(...nodes);}
    addEventListener(){}
    removeAttribute(name){delete this[name];}
  }
  const deps={search:{value:""},node:(_tag,_cls,value)=>new Element(value),$:id=>{
    assert.equal(id,"group-people");return root;},count(){},reports,group,rows,
    memberMatcher:helpers.memberMatcher,memberRole:helpers.memberRole,setMemberName:helpers.setMemberName,
    identitySuffixes:helpers.identitySuffixes,line:helpers.line,
    memberDisambiguators(people){projections++;return helpers.memberDisambiguators(people);},
    projectMemberLabels(people,previous){const next=helpers.projectMemberLabels(people,previous);if(next!==previous)projections++;return next;}};
  const create=Function(...Object.keys(deps),"let people=rows, mode='add',labelProjection,teamLabels,listProjection;const selected=new Set(),expanded=new Set();"+
    "const state=()=>({members:rows});"+list+"\nreturn {draw(term,next){search.value=term;mode=next;list();},"+
    "reopen(next){"+resetClose+"rows=next;"+resetOpen+"}};")(...Object.values(deps));
  return {draw(term,mode){create.draw(term,mode);return root.rows.map(row=>row.dataset.member?[
      row.dataset.member,row.children[0].children[0].ariaLabel,row.children[0].children[1].children.map(n=>n.textContent),
      row.children[1]?.children[0].ariaLabel]:[row.textContent]);},
    reopen:create.reopen,get projections(){return projections;}};
}
const people=n=>Array.from({length:n},(_,i)=>({id:"fictional-"+i,name:i%35===0?"École":i%35===1?"E\u0301cole":i%35===2?"École · Reader · Research":"Reader "+i,
  role:i%3?"Reviewer":"Engineer",sector:i%2?"studio":"Research",working:false}));
function reference(helpers,rows,group,reports,term,mode){
  const all=helpers.memberDisambiguators(rows);
  const primary=p=>[p.name,all.get(p.id)].filter(Boolean).join(", ");
  const teams=rows.filter(p=>reports.has(p.id)).map(p=>({id:p.id,label:"Whole team · "+primary(p)}));
  const marks=helpers.identitySuffixes(teams,p=>p.label,p=>p.id,{reserved:rows.map(p=>[p.id,primary(p)])});
  const teamNames=new Map(teams.map(p=>[p.id,helpers.line(p.label,marks.get(p.id))]));
  const filtered=rows.filter(p=>mode==="remove"?group.members.includes(p.id):!group?.members.includes(p.id)||reports.has(p.id)).filter(helpers.memberMatcher(term.trim()));
  const rendered=filtered.slice(0,100).map(p=>{
    const detail=all.get(p.id),current=group?.members.includes(p.id);
    return [p.id,[p.name,detail].filter(Boolean).join(", "),[helpers.memberDisplayName(p.name),current&&mode==="add"?
      ["Already here · add team",detail].filter(Boolean).join(" · "):detail||helpers.memberRole(p)],
      teamNames.get(p.id)];
  });
  if(!rendered.length)rendered.push(["No matching members."]);
  if(filtered.length>rendered.length)rendered.push(["Search by name to see more people."]);
  return rendered;
}
test("Group picker reuses current exact display labels across prepared searches and modes",async()=>{
  const h=await ui,rows=people(1000),group={members:rows.slice(0,100).map(p=>p.id)};
  const reports=new Map(rows.filter((_,i)=>i%20===0).map(p=>[p.id,[]]));
  const f=fixture(h,rows,group,reports);
  for(const mode of ["add","remove"])for(const term of ["","reader","École","ecole","E\u0301cole","fictional-999","  reader 23  ","no match"]){
    const got=f.draw(term,mode),expected=reference(h,rows,group,reports,term,mode);
    assert.deepEqual(got,expected,mode+" "+term);
  }
  assert.equal(f.projections,1);
  const create=fixture(h,rows,null,reports);
  for(const term of ["","Reader","École","fictional-999","no match"])
    assert.deepEqual(create.draw(term,"create"),reference(h,rows,null,reports,term,"create"));
  assert.equal(create.projections,1);
  rows[500].working=true;rows[0].manager_id="new-manager";
  assert.deepEqual(f.draw("École","add"),reference(h,rows,group,reports,"École","add"));
  assert.equal(f.projections,1);
});
test("Exact raw identity, name, role, sector, order and new picker lifetime invalidate labels",async()=>{
  const h=await ui,rows=people(120),group={members:[]},reports=new Map(),f=fixture(h,rows,group,reports);
  const check=()=>assert.deepEqual(f.draw("","add"),reference(h,rows,group,reports,"","add"));
  check();assert.equal(f.projections,1);
  const changes=[()=>rows[0].name="Renamed",()=>rows[1].role="Lead",()=>rows[2].sector="New department",
    ()=>rows[3].id="new-id",()=>rows.reverse(),()=>rows.push({...rows[0],id:"late"}),()=>rows.pop()];
  for(const [i,change] of changes.entries()){change();check();assert.equal(f.projections,i+2);}
  // New picker opening with otherwise equal rows still uses a fresh snapshot.
  const next=rows.map(p=>({...p}));f.reopen(next);
  assert.deepEqual(f.draw("","add"),reference(h,next,group,reports,"","add"));assert.equal(f.projections,9);
  next[0].name="Fresh profile";assert.deepEqual(f.draw("","add"),reference(h,next,group,reports,"","add"));assert.equal(f.projections,10);
});
