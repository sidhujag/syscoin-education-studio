// Exact detached ordinary viewer manager captions and hierarchy display. No application mount, requests,
// actions, task operation, browser geometry, or external data.
const {test}=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const source=fs.readFileSync(path.join(__dirname,"../portal/app.js"),"utf8");
function take(a,b){const i=source.indexOf(a),j=source.indexOf(b,i+a.length);assert.ok(i>=0&&j>i,a);return source.slice(i,j);}
const labels=take("const rosterRole=","const coordinatorId=");
const uiSource=fs.readFileSync(path.join(__dirname,"../portal/ui.js"),"utf8");
const ui=import("data:text/javascript;base64,"+Buffer.from(uiSource).toString("base64"));
const directory=take('  const list=$("people"),rows=people.length?people:[null];','  directoryRendered=visibleMark;');
const cards=take("function cardState(","// The shared manager index"),branches=take("function reportBranch(","const plannedDepartments=");
const draw=take('    const sameRoot=$("root").querySelector','    return;\n  }\n  $("root").replaceChildren();');
const choices=take('  for(const tree of $("branches").querySelectorAll(".report-tree"))','  const hierarchy=');
function fixture(people,helpers,compact=false){
 let nodes=0,cardsBuilt=0,document={activeElement:null};
 class El{
  constructor(tag,cls="",value=""){this.tagName=tag;this.className=cls;this.own=value;this.children=[];this.dataset={};this.attrs={};this.parent=null;this.open=false;}
  append(...rows){for(const n of rows){n.parent=this;this.children.push(n);}}
  prepend(...rows){for(const n of rows){n.parent=this;this.children.unshift(n);}}
  replaceChildren(...rows){for(const child of this.children)child.parent=null;this.children=[];this.append(...rows);}
  replaceWith(n){const parent=this.parent,i=parent.children.indexOf(this);parent.children[i]=n;n.parent=parent;this.parent=null;}
  remove(){const parent=this.parent;parent.children.splice(parent.children.indexOf(this),1);this.parent=null;}
  setAttribute(k,v){this.attrs[k]=v;}
  contains(n){return n===this||this.children.some(child=>child.contains(n));}
  get parentNode(){return this.parent;}
  get nextSibling(){return this.parent?.children[this.parent.children.indexOf(this)+1]||null;}
  insertBefore(n,before){if(n===before)return;if(n.parent)n.remove();const i=before?this.children.indexOf(before):this.children.length;assert.ok(i>=0);this.children.splice(i,0,n);n.parent=this;}
  get lastElementChild(){return this.children.at(-1);}get childNodes(){return this.children;}get lastChild(){return this.children.at(-1);}get firstElementChild(){return this.children[0];}
  get textContent(){return this.own+this.children.map(n=>n.textContent).join("");}
  get isConnected(){return this===root||this===forest||this===peopleList||!!this.parent&&this.parent.isConnected;}
  focus(){document.activeElement=this;}
  matches(selector){return selector==="[data-member]"?this.dataset.member!==undefined:selector.startsWith(".")?this.className.split(" ").includes(selector.slice(1)):false;}
  querySelectorAll(selector){return this.children.flatMap(n=>[...(n.matches(selector)?[n]:[]),...n.querySelectorAll(selector)]);}
  querySelector(selector){return this.querySelectorAll(selector)[0]||null;}
  closest(selector){assert.equal(selector,"#branches > .report-branch");let top=this;while(top.parent&&top.parent!==forest)top=top.parent;return top.parent===forest?top:null;}
  shape(){return [this.tagName,this.className,this.own,this.dataset,this.attrs,this.open,this.title,this.ariaLabel,this.children.map(n=>n.shape())];}
  isEqualNode(other){return JSON.stringify(this.shape())===JSON.stringify(other.shape());}
 }
 const root=new El("div"),forest=new El("div"),peopleList=new El("div"),roster=new Map(people.map(p=>[p.id,p]));
 const node=(tag,cls="",value="")=>{nodes++;if(tag==="button"&&cls.startsWith("person "))cardsBuilt++;return new El(tag,cls,value);};
 const build=Function("node","root","forest","peopleList","roster","compact","helpers","document",`
  const branchChoices=new Map(),$=id=>id==="root"?root:id==="branches"?forest:peopleList,
  hasRail=()=>compact,operatingRoster=()=>compact;
  const {memberDisambiguators,memberMatcher,memberRole,memberIdentity,memberDisplayName}=helpers;
  let rosterLabels;const personDirectoryVersions=new WeakMap(),settleOwnerPeopleLayout=()=>{};
  const refreshLabels=()=>{rosterLabels=memberDisambiguators(roster.values());};
  ${labels}
  const directReports=id=>[...roster.values()].filter(p=>p.manager_id===id);
  const setMemberName=(el,name)=>{el.own=name;return el;},activityLabel=p=>p.activity||"",lastActivity=()=>"No shared updates",workingNow=p=>!!p.working,reportedActivity=()=>null;
  const assignmentStage=a=>a.stage||"",elapsed=at=>String(at),avatar=p=>node("span","avatar",p.name);
  ${cards}\n${branches}
  return {hierarchy(first,passive=true){refreshLabels();${choices}\n${draw}},
    people(term,passive=true){refreshLabels();const people=[...roster.values()].filter(memberMatcher(term)),empty="No matching members.";${directory}},
    contact(id){refreshLabels();return rosterContact(roster.get(id));}};
 `);
 const run=build(node,root,forest,peopleList,roster,compact,helpers,document);
 return {draw(passive=true){run.hierarchy(people[0],passive)},drawPeople(term){run.people(term)},contact:run.contact,peopleList,order(rows){roster.clear();for(const p of rows)roster.set(p.id,p);},root,forest,document,counts:()=>({nodes,cards:cardsBuilt}),
  members(){return [...root.querySelectorAll("[data-member]"),...forest.querySelectorAll("[data-member]")]}};
}
// Public viewer rows use the same current name/role/sector/manager_id fields
// as the existing detached hierarchy and mounted public hierarchy fixtures.
// Managers have distinct current member IDs, no synthetic task or private data.
const rows=()=>[
 {id:"coordinator",name:"Studio lead",role:"Coordinator",sector:"studio"},
 {id:"eng",name:"Fictional shared lead",role:"Lead",sector:"studio",manager_id:"coordinator"},
 {id:"dev-1",name:"Fictional shared lead",role:"Lead",sector:"studio",manager_id:"coordinator"},
 {id:"reader-a",name:"Child reader A",role:"Contributor",sector:"studio",manager_id:"eng"},
 {id:"reader-b",name:"Child reader B",role:"Contributor",sector:"studio",manager_id:"dev-1"},
 {id:"reader-c",name:"Child reader C",role:"Contributor",sector:"studio",manager_id:"coordinator"}
];
const structure=el=>el.querySelector(".person-structure")?.textContent;
const member=(f,id)=>f.members().find(el=>el.dataset.member===id);
function peopleCaptions(f){
 f.drawPeople("Child reader");
 const list=f.peopleList.querySelectorAll("[data-member]");
 assert.deepEqual(list.map(el=>el.dataset.member),["reader-a","reader-b","reader-c"]);
 return list;
}
function hierarchy(f){
 f.draw();
 for(const branch of f.forest.children){
  const tree=branch.querySelector(".report-tree");
  if(tree&&!tree.open){tree.open=true;tree.ontoggle();}
 }
}
test("Viewer child-only People same-name same-role managers show exact distinct IDs, consistent with hierarchy",async()=>{
 const f=fixture(rows(),await ui);
 const children=peopleCaptions(f);
 assert.equal(structure(children[0]),"Reports to Fictional shared lead · Lead · Coordination · eng");
 assert.equal(structure(children[1]),"Reports to Fictional shared lead · Lead · Coordination · dev-1");
 assert.equal(structure(children[2]),"Reports to Studio lead");
 hierarchy(f);
 for(const [id,child] of [["eng","reader-a"],["dev-1","reader-b"]]){
  const summary=f.forest.querySelectorAll(".report-summary").find(el=>el.dataset.reportBranch===id);
  assert.equal(summary.attrs["aria-label"],f.contact(id)+" · 1 direct report");
  assert.equal(structure(member(f,child)),"Reports to "+f.contact(id));
 }
});
test("Viewer duplicate names with different roles show each exact role caption",async()=>{
 const roster=rows();roster[2].role="Reviewer";
 const f=fixture(roster,await ui),children=peopleCaptions(f);
 assert.equal(structure(children[0]),"Reports to Fictional shared lead · Lead · Coordination");
 assert.equal(structure(children[1]),"Reports to Fictional shared lead · Reviewer · Coordination");
});
test("Unique manager names remain unqualified and absent manager has no invented caption",async()=>{
 const roster=rows();roster[2].name="Other lead";const f=fixture(roster,await ui);
 const children=peopleCaptions(f);
 assert.deepEqual(children.map(structure),["Reports to Fictional shared lead","Reports to Other lead","Reports to Studio lead"]);
 assert.equal(structure(f.peopleList.querySelector("[data-member]")),structure(children[0]));
 f.drawPeople("Studio lead");
 const root=f.peopleList.querySelector("[data-member]");
 assert.equal(root.dataset.member,"coordinator");
 assert.equal(structure(root),"3 direct reports");
});
test("Accepted name collision appearance/removal updates child cards but preserves unrelated row and synthetic focus",async()=>{
 const roster=rows();roster[2].name="Other lead";const f=fixture(roster,await ui);
 const prior=peopleCaptions(f),held=prior[2];held.focus();
 const old=prior.slice();
 peopleCaptions(f);assert.deepEqual(f.peopleList.children,old);
 roster[2].name=roster[1].name;
 const next=peopleCaptions(f);
 assert.equal(structure(next[0]),"Reports to Fictional shared lead · Lead · Coordination · eng");
 assert.equal(structure(next[1]),"Reports to Fictional shared lead · Lead · Coordination · dev-1");
 assert.notEqual(next[0],old[0]);assert.notEqual(next[1],old[1]);
 assert.equal(next[2],held);assert.ok(held.isConnected);assert.equal(f.document.activeElement,held);
 roster[2].name="Other lead";
 const current=peopleCaptions(f);
 assert.deepEqual(current.map(structure),["Reports to Fictional shared lead","Reports to Other lead","Reports to Studio lead"]);
 assert.equal(current[2],held);assert.equal(f.document.activeElement,held);
});
test("Operating People caption projection remains exact for duplicates",async()=>{
 const f=fixture(rows(),await ui,true),children=peopleCaptions(f);
 assert.equal(structure(children[0]),"Reports to Fictional shared lead · Lead · Coordination · eng");
 assert.equal(structure(children[1]),"Reports to Fictional shared lead · Lead · Coordination · dev-1");
});
