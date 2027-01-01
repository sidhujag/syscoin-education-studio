// Exact detached read-only project rendering loop. No product startup,
// API, operations, or browser; count modeled DOM factory calls.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict"),{test}=require("node:test");
const root=path.join(__dirname,"../portal"),source=fs.readFileSync(path.join(root,"community.js"),"utf8"),ui=import("data:text/javascript;base64,"+Buffer.from(fs.readFileSync(path.join(root,"ui.js"),"utf8")).toString("base64"));
const slice=(a,b,at=0)=>{const s=source.indexOf(a,at),e=source.indexOf(b,s);assert.ok(s>=0&&e>s,a);return source.slice(s,e)};
const section=slice("function section(","function form("),labels=slice("function projectLabels(","// A closed native select"),caption=slice("function updateScheduleCaption(","function field(");
const dateReader=source.includes("function projectDateReader(")?slice("function projectDateReader(","function section("):"";
const loop=slice("    for(const p of projects){","    let restoreSelection;",source.indexOf("  function draw("));
const indexes=slice("  function uniqueIndex(","  const draftField=");
const nameDraw=source.match(/    const (?:date=projectDateReader\(passiveReader\),)?projectNames=projectLabels\(projects(?:,date)?\);/)?.[0];assert.ok(nameDraw);
async function fixture(){
 const {identitySuffixes,line}=await ui;
 let made=0,dates=0,checks=0,selectionReads=0,rows=[],locale="en-US",zone="UTC";
 class Text{
  constructor(data){this.data=String(data);}
  get textContent(){return this.data;}
  get length(){return this.data.length;}
  replaceData(start,count,content){this.data=this.data.slice(0,start)+content+this.data.slice(start+count);}
 }
 class El{
  constructor(tag,cls,value){this.tag=tag;this.cls=cls;this.children=value===undefined?[]:[new Text(value)];this.dataset={};this.open=false;}
  append(...parts){this.children.push(...parts.map(p=>typeof p==="string"?new Text(p):p));}
  get firstChild(){return this.children[0];}
  get textContent(){return this.children.map(x=>x.textContent).join("");}
  set textContent(v){this.children=[new Text(v)];}
  querySelector(q){assert.equal(q,":scope > summary");return this.children.find(x=>x.tag==="summary");}
  querySelectorAll(q){assert.equal(q,":scope > small");return this.children.filter(x=>x.tag==="small");}
  isEqualNode(other){checks++;return JSON.stringify(this)===JSON.stringify(other);}
 }
 const node=(...args)=>{made++;return new El(...args);},date=x=>{dates++;return new Date(x*1000).toLocaleString(locale,{timeZone:zone});},fail=()=>assert.fail("unexpected non-passive branch");
 const projectSummary=box=>box.querySelector(":scope > summary"),window={getSelection(){selectionReads++;return null;}},statusText=(el,value)=>{el.textContent=value;};
 const render=Function("node","identitySuffixes","line","date","projectSummary","window","statusText","member","actionRow","Text",section+"\n"+labels+"\n"+caption+"\n"+indexes+"\n"+dateReader+"\nconst readerRows=new WeakMap(),readingProjects=new WeakSet(),account={role:'viewer'};return (projects,previous,formatKey,passiveReader)=>{const priorProjects=indexedProjects(previous),currentProjects=uniqueIndex(projects,p=>String(p.id)),open=new Set(previous.filter(b=>b.open).map(b=>b.dataset.project)),children=[],owner=false,can_invite=false,sent=null,now=1800000000,forms=new Map();"+nameDraw+loop+"return children;}")(node,identitySuffixes,line,date,projectSummary,window,statusText,fail,fail,Text);
 const draw=(projects,passive=true)=>{const old=rows,before={made,dates,checks,selectionReads};rows=render(projects,old,JSON.stringify(new Intl.DateTimeFormat(locale,{timeZone:zone,hour:"numeric"}).resolvedOptions()),passive);return {rows,retained:rows.filter(r=>old.includes(r)).length,made:made-before.made,dates:dates-before.dates,checks:checks-before.checks,selectionReads:selectionReads-before.selectionReads};};
 return {draw,format:(l,z)=>{locale=l;zone=z;}};
}
const now=1800000000;
// Exact existing multi-project viewer fixture shape (passiveCommunityRead),
// no members, contribution data, or action rows.
const projects=n=>Array.from({length:n},(_,i)=>({id:"reading-"+i,label:"Educational project "+i,kind:"general",brief:"Ordinary reading notes "+i,start:now-100,initial_end:now+604800,end:now+1209600,members:[],evidence:[]}));
const summary=r=>r.querySelector(":scope > summary"),dates=r=>r.querySelectorAll(":scope > small");
for(const n of [1,16])test("Passive Community changed view only builds affected read-only rows "+n,async()=>{
 const f=await fixture(),p=projects(n),first=f.draw(p,false);
 first.rows[0].open=false;
 // The outer passive poll already skips wholly identical snapshots. This
 // directly qualifies unchanged row reuse during a redraw forced by a phase.
 const equal=f.draw(structuredClone(p));
 assert.equal(equal.retained,n);assert.equal(equal.rows[0].open,false);assert.deepEqual(equal.rows,first.rows);assert.equal(equal.selectionReads,0);
 p[n-1]={...p[n-1],brief:"Ordinary revised reading notes "+(n-1)};
 const changed=f.draw(p);
 assert.equal(changed.retained,n-1);assert.notEqual(changed.rows[n-1],equal.rows[n-1]);assert.equal(changed.rows[n-1].children[1].textContent,p[n-1].brief);assert.equal(changed.selectionReads,0);
 for(const [index,row] of changed.rows.entries())assert.equal(row===equal.rows[index],index!==n-1);
 console.log("COMMUNITY_PROJECTION",JSON.stringify({n,initial:[first.made,first.dates],equal:[equal.made,equal.dates,equal.retained],changed:[changed.made,changed.dates,changed.retained]}));
 assert.deepEqual([equal.made,equal.dates,changed.made,changed.dates],[0,1,6,3]);
});
test("Sibling arrival and retirement update both actual collision captions",async()=>{
 const f=await fixture(),p=projects(16),first=f.draw(p,false);
 const added={...projects(17)[16],label:p[0].label};const next=f.draw([...p,added]);
 assert.equal(next.retained,15);assert.notEqual(next.rows[0],first.rows[0]);
 assert.equal(summary(next.rows[0]).textContent,p[0].label+" · Project "+p[0].id);
 assert.equal(summary(next.rows[16]).textContent,added.label+" · Project "+added.id);
 assert.equal(next.made,14);
 const retired=f.draw(p);assert.equal(retired.retained,15);assert.equal(summary(retired.rows[0]).textContent,p[0].label);assert.equal(retired.made,6);
 const reordered=f.draw([...p].reverse());assert.equal(reordered.retained,16);assert.deepEqual(reordered.rows,retired.rows.slice().reverse());assert.equal(reordered.made,0);
});
test("Exact local format change updates dates on retained rows then stabilizes",async()=>{
 const f=await fixture(),p=projects(16),first=f.draw(p,false),oldDates=dates(first.rows[0]),texts=oldDates.map(e=>e.firstChild),old=oldDates.map(e=>e.textContent);
 f.format("fr-FR","America/Los_Angeles");const changed=f.draw(p);
 assert.equal(changed.retained,16);assert.notDeepEqual(dates(changed.rows[0]).map(e=>e.textContent),old);
 const stamp=x=>new Date(x*1000).toLocaleString("fr-FR",{timeZone:"America/Los_Angeles"}),expected=["Initial week · "+stamp(p[0].start)+" – "+stamp(p[0].initial_end),"Follow-up · "+stamp(p[0].initial_end)+" – "+stamp(p[0].end)];
 for(const row of changed.rows)assert.deepEqual(dates(row).map(e=>e.textContent),expected);
 for(const [i,label] of dates(changed.rows[0]).entries())assert.equal(label.firstChild,texts[i]);assert.equal(changed.selectionReads,32);
 const next=f.draw(p);assert.equal(next.retained,16);assert.equal(next.made,0);assert.equal(next.dates,1);assert.equal(next.selectionReads,0);
 const explicit=f.draw(p,false);assert.equal(explicit.retained,0);assert.equal(explicit.made,96);assert.equal(explicit.dates,64);
});
test("Duplicate exact IDs cannot reuse a prior unique current row",async()=>{
 const f=await fixture(),p=projects(1),first=f.draw(p,false);
 const duplicate=f.draw([p[0],{...p[0]}]);assert.equal(duplicate.retained,0);assert.ok(duplicate.rows.every(r=>r!==first.rows[0]));
 const recovered=f.draw(p);assert.equal(recovered.retained,0);assert.equal(summary(recovered.rows[0]).textContent,p[0].label);
});
