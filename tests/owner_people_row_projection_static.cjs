const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict"),{test}=require("node:test");
const source=fs.readFileSync(path.join(__dirname,"../portal/app.js"),"utf8");
function take(a,b){const x=source.indexOf(a),y=source.indexOf(b,x+a.length);assert.ok(x>=0&&y>x,a);return source.slice(x,y);}
const render=take('  const list=$("people"),rows=','  directoryRendered=visibleMark;');
const cards=take('function cardState(', '// The shared manager index');
function fixture(people){
  let nodes=0,cardsBuilt=0,settles=0,inspected=[],tasks=[];
  class El{
    constructor(tag,cls="",value=""){this.tagName=tag;this.className=cls;this.own=value;this.children=[];this.dataset={};this.attrs={};this.parent=null;}
    append(...items){for(const n of items){n.parent=this;this.children.push(n);}}
    prepend(...items){for(const n of items)n.parent=this;this.children.unshift(...items);}
    setAttribute(k,v){this.attrs[k]=v;}
    replaceWith(n){const parent=this.parent,i=parent.children.indexOf(this);parent.children[i]=n;n.parent=parent;this.parent=null;}
    remove(){const parent=this.parent;parent.children.splice(parent.children.indexOf(this),1);this.parent=null;}
    contains(n){return n===this||this.children.some(child=>child.contains(n));}
    get parentNode(){return this.parent;}
    get nextSibling(){return this.parent?.children[this.parent.children.indexOf(this)+1]||null;}
    insertBefore(n,before){if(n===before)return;if(n.parent)n.remove();const i=before?this.children.indexOf(before):this.children.length;assert.ok(i>=0);this.children.splice(i,0,n);n.parent=this;}
    get lastElementChild(){return this.children.at(-1);}
    focus(){}
    shape(){return [this.tagName,this.className,this.own,this.dataset,this.attrs,this.title,this.ariaLabel,this.children.map(n=>n.shape())];}
    isEqualNode(other){return JSON.stringify(this.shape())===JSON.stringify(other.shape());}
  }
  const node=(tag,cls="",value="")=>{nodes++;if(tag==="button"&&cls==="person ")cardsBuilt++;return new El(tag,cls,value);};
  const list=new El("div"),roster=new Map(people.map(p=>[p.id,p]));
  const build=Function("node","list","roster","settle","inspect","openTeamTask",`
    const document={activeElement:null};
    let compact=true,rail=true;const personDirectoryVersions=new WeakMap();
    const $=()=>list,hasRail=()=>rail,operatingRoster=()=>compact,owner=()=>true,chat={focusComposer(){}};
    const directReports=id=>[...roster.values()].filter(p=>p.manager_id===id),rosterRole=p=>p.role||"Worker";
    const rosterContact=p=>[p.name,p.contact].filter(Boolean).join(" · "),memberDisplayName=s=>s,setMemberName=(el,name)=>{el.own=name;return el;};
    const activityLabel=p=>p.activity||"",lastActivity=()=>"No shared updates",workingNow=p=>!!p.working,reportedActivity=()=>null;
    const assignmentStage=a=>a.stage||"",elapsed=at=>String(at),avatar=p=>{const face=node("span","avatar",p.name);face.dataset.portrait=p.portrait;return face;};
    const settleOwnerPeopleLayout=settle;
    ${cards}
    return {draw(people){const passive=true,empty="No matching members.";${render}},mode(c,r){compact=c;rail=r;}};
  `);
  const pane=build(node,list,roster,()=>settles++,id=>inspected.push(id),key=>tasks.push(key));
  return {...pane,list,nodes:()=>nodes,cards:()=>cardsBuilt,settles:()=>settles,inspected,tasks};
}
const agents=()=>Array.from({length:100},(_,i)=>({id:"agent-"+i,name:"Fictional agent "+i,role:"Worker",sector:"studio",portrait:"p01",contact:"Worker",assignment:{key:"task:"+i,title:"Fictional task",stage:"Working",active:true,at:99}}));
test("One changed owner activity row does not recreate 99 equivalent current cards",()=>{
  const people=agents(),f=fixture(people);f.draw(people);const previous=[...f.list.children],nodes=f.nodes(),cards=f.cards();
  people[41].activity="A new fictional activity";f.draw(people);
  console.log("OWNER_PEOPLE_ALLOCATIONS",JSON.stringify({cards:f.cards()-cards,nodes:f.nodes()-nodes}));
  assert.equal(f.cards()-cards,1);assert.ok(f.nodes()-nodes<30);
  assert.notEqual(f.list.children[41],previous[41]);for(let i=0;i<100;i++)if(i!==41)assert.equal(f.list.children[i],previous[i]);
  assert.equal(f.settles(),2);
});
test("Exact current task, contact title, rail/mode, and changed order retire prior view",()=>{
  const people=agents().slice(0,3),f=fixture(people);f.draw(people);
  let previous=f.list.children[0];people[0].contact="New exact contact mark";f.draw(people);
  assert.notEqual(f.list.children[0],previous);assert.match(f.list.children[0].children[0].title,/New exact contact mark/);
  previous=f.list.children[0];const oldAction=previous.children[1];people[0].assignment={...people[0].assignment,key:"replacement"};f.draw(people);
  assert.notEqual(f.list.children[0],previous);oldAction.onclick();assert.deepEqual(f.tasks,[]);f.list.children[0].children[1].onclick();assert.deepEqual(f.tasks,["replacement"]);
  previous=f.list.children[0];f.mode(false,false);f.draw(people);assert.notEqual(f.list.children[0],previous);assert.equal(f.list.children[0].dataset.member,people[0].id);
  f.list.children[0].onclick({detail:1});assert.deepEqual(f.inspected,[people[0].id]);
  f.draw(people.slice(1));assert.equal(f.list.children[0].dataset.member,people[1].id);assert.equal(f.list.children.length,2);
  f.draw([]);assert.equal(f.list.children[0].own,"No matching members.");
});
