// Exact detached ordinary hierarchy display. No application mount, requests,
// actions, task operation, browser geometry, or external data.
const {test}=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const source=fs.readFileSync(path.join(__dirname,"../portal/app.js"),"utf8");
function take(a,b){const i=source.indexOf(a),j=source.indexOf(b,i+a.length);assert.ok(i>=0&&j>i,a);return source.slice(i,j);}
const cards=take("function cardState(","// The shared manager index"),branches=take("function reportBranch(","const plannedDepartments=");
const draw=take('    const sameRoot=$("root").querySelector','    return;\n  }\n  $("root").replaceChildren();');
const choices=take('  for(const tree of $("branches").querySelectorAll(".report-tree"))','  const hierarchy=');
function fixture(people,compact=true){
 let nodes=0,cardsBuilt=0,document={activeElement:null};
 class El{
  constructor(tag,cls="",value=""){this.tagName=tag;this.className=cls;this.own=value;this.children=[];this.dataset={};this.attrs={};this.parent=null;this.open=false;}
  append(...rows){for(const n of rows){n.parent=this;this.children.push(n);}}
  prepend(...rows){for(const n of rows){n.parent=this;this.children.unshift(n);}}
  replaceChildren(...rows){for(const child of this.children)child.parent=null;this.children=[];this.append(...rows);}
  replaceWith(n){const parent=this.parent,i=parent.children.indexOf(this);parent.children[i]=n;n.parent=parent;this.parent=null;}
  remove(){const parent=this.parent;parent.children.splice(parent.children.indexOf(this),1);this.parent=null;}
  setAttribute(k,v){this.attrs[k]=v;}
  get childNodes(){return this.children;}get lastChild(){return this.children.at(-1);}get firstElementChild(){return this.children[0];}
  get textContent(){return this.own+this.children.map(n=>n.textContent).join("");}
  get isConnected(){return this===root||this===forest||!!this.parent&&this.parent.isConnected;}
  focus(){document.activeElement=this;}
  matches(selector){return selector==="[data-member]"?this.dataset.member!==undefined:selector.startsWith(".")?this.className.split(" ").includes(selector.slice(1)):false;}
  querySelectorAll(selector){return this.children.flatMap(n=>[...(n.matches(selector)?[n]:[]),...n.querySelectorAll(selector)]);}
  querySelector(selector){return this.querySelectorAll(selector)[0]||null;}
  closest(selector){assert.equal(selector,"#branches > .report-branch");let top=this;while(top.parent&&top.parent!==forest)top=top.parent;return top.parent===forest?top:null;}
  shape(){return [this.tagName,this.className,this.own,this.dataset,this.attrs,this.open,this.title,this.ariaLabel,this.children.map(n=>n.shape())];}
  isEqualNode(other){return JSON.stringify(this.shape())===JSON.stringify(other.shape());}
 }
 const root=new El("div"),forest=new El("div"),roster=new Map(people.map(p=>[p.id,p]));
 const node=(tag,cls="",value="")=>{nodes++;if(tag==="button"&&cls.startsWith("person "))cardsBuilt++;return new El(tag,cls,value);};
 const build=Function("node","root","forest","roster","compact",`
  const branchChoices=new Map(),$=id=>id==="root"?root:forest,hasRail=()=>compact,operatingRoster=()=>compact;
  const directReports=id=>[...roster.values()].filter(p=>p.manager_id===id),rosterRole=p=>p.role,rosterContact=p=>p.name;
  const memberDisplayName=s=>s,setMemberName=(el,name)=>{el.own=name;return el;},activityLabel=p=>p.activity||"",lastActivity=()=>"No shared updates",workingNow=p=>!!p.working,reportedActivity=()=>null;
  const assignmentStage=a=>a.stage||"",elapsed=at=>String(at),avatar=p=>node("span","avatar",p.name);
  ${cards}\n${branches}
  return (first,passive=true)=>{${choices}\n${draw}};
 `);
 const run=build(node,root,forest,roster,compact);
 return {draw(passive=true){run(people[0],passive)},order(rows){roster.clear();for(const p of rows)roster.set(p.id,p);},root,forest,document,counts:()=>({nodes,cards:cardsBuilt}),
  members(){return [...root.querySelectorAll("[data-member]"),...forest.querySelectorAll("[data-member]")]}};
}
const people=()=>Array.from({length:65},(_,i)=>({id:"fictional-"+i,name:"Fictional reader "+i,role:i<=8?"Lead":"Contributor",sector:"studio",manager_id:i===0?undefined:i<=8?"fictional-0":"fictional-"+(1+Math.floor((i-9)/7))}));
test("One changed visible hierarchy caption constructs only one of eight expanded branches",()=>{
 const rows=people(),f=fixture(rows);f.draw();assert.equal(f.members().length,65);const root=f.root.firstElementChild,prior=f.forest.children.slice(),order=f.members().map(el=>el.dataset.member),count=f.counts(),held=f.members()[3];held.focus();
 rows[41].role="Updated role caption";f.draw();const after=f.counts(),changed=f.forest.children.map((el,i)=>el!==prior[i]);
 console.log("HIERARCHY_ALLOCATIONS",{cards:after.cards-count.cards,nodes:after.nodes-count.nodes,changed});
 assert.equal(after.cards-count.cards,8);assert.ok(after.nodes-count.nodes<100);assert.equal(f.root.firstElementChild,root);assert.equal(changed.filter(Boolean).length,1);
 assert.deepEqual(f.members().map(el=>el.dataset.member),order);assert.equal(f.document.activeElement,held);assert.ok(held.isConnected);
 const next=f.forest.children.slice(),stable=f.counts();f.draw();assert.deepEqual(f.counts(),stable);assert.deepEqual(f.forest.children,next);
 const reordered=[...rows];[reordered[7],reordered[8]]=[reordered[8],reordered[7]];f.order(reordered);f.draw();
 assert.deepEqual(f.forest.children.map(el=>el.querySelector("[data-member]").dataset.member),[...rows.slice(1,7),rows[8],rows[7]].map(p=>p.id));
 assert.deepEqual(f.forest.children.slice(0,6),next.slice(0,6));assert.equal(f.document.activeElement,held);assert.ok(held.isConnected);
});
test("Local collapse invalidates prior visible projection; hidden caption and reopening use current data",()=>{
 const rows=people(),f=fixture(rows);f.draw();const tree=f.forest.firstElementChild.querySelector(".report-tree");tree.open=false;tree.ontoggle();assert.equal(f.members().length,58);
 f.draw();const before=f.counts(),branch=f.forest.firstElementChild;rows[9].role="Changed hidden caption";f.draw();assert.deepEqual(f.counts(),before);assert.equal(f.forest.firstElementChild,branch);
 const now=branch.querySelector(".report-tree");now.open=true;now.ontoggle();assert.equal(f.members().length,65);const current=f.members().find(el=>el.dataset.member===rows[9].id);assert.match(current.textContent,/Changed hidden caption/);
 f.draw();assert.ok(f.members().some(el=>el===current),"Same current visible caption remains attached");
});

 test("Eight sequential local expansions preserve their exact visible versions before a passive sibling update",()=>{
 const rows=people(),f=fixture(rows,false);f.draw();assert.equal(f.members().length,9);
 for(const branch of f.forest.children){const tree=branch.querySelector(".report-tree");tree.open=true;tree.ontoggle();}
 assert.equal(f.members().length,65);const prior=f.forest.children.slice(),root=f.root.firstElementChild,held=f.members()[3],order=f.members().map(el=>el.dataset.member),before=f.counts();held.focus();
 f.draw();assert.deepEqual(f.counts(),before);assert.deepEqual(f.forest.children,prior);assert.equal(f.root.firstElementChild,root);
 rows[41].role="Updated role caption after expansion";f.draw();const after=f.counts();
 assert.equal(after.cards-before.cards,8);assert.ok(after.nodes-before.nodes<100);assert.deepEqual(f.forest.children.map((el,i)=>el===prior[i]),[true,true,true,true,false,true,true,true]);
 assert.deepEqual(f.members().map(el=>el.dataset.member),order);assert.ok(f.document.activeElement===held&&held.isConnected);
 });
 test("A new visible caption before a local toggle cannot be stamped as already rendered",()=>{
 const rows=people(),f=fixture(rows,false);f.draw();const prior=f.forest.firstElementChild,tree=prior.querySelector(".report-tree");
 rows[1].role="Exact new lead caption";tree.open=true;tree.ontoggle();
 assert.doesNotMatch(prior.querySelector("[data-member]").textContent,/Exact new lead caption/);
 f.draw();assert.notEqual(f.forest.firstElementChild,prior);assert.match(f.forest.firstElementChild.querySelector("[data-member]").textContent,/Exact new lead caption/);
 });
