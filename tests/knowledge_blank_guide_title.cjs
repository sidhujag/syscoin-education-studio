// Pure detached label projection from the actual card and detail headings.
// Fictional titles only; no library read, record, request, or action.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {test}=require("node:test"),read=name=>fs.readFileSync(path.join(__dirname,"../portal",name),"utf8");
const ui=read("ui.js"),source=read("knowledge.js");
const slice=(text,a,b)=>{
 const start=text.indexOf(a),end=text.indexOf(b,start);assert.ok(start>=0&&end>start,a);
 return text.slice(start,end);
};
const shared=[
 slice(ui,"export const visibleName=","// Reserve complete rendered labels").replace("export ",""),
 slice(ui,"export function identitySuffixes(","// Keep readable schema keys verbatim.").replace("export ",""),
 ui.match(/^export const authoredDisplayName=.*$/m)[0].replace("export ",""),
 ui.match(/^export const line=.*$/m)[0].replace("export ",""),
 ui.match(/^export const memberDisplayName=.*$/m)[0].replace("export ",""),
 slice(ui,"export const calendarDate=","export const labelPair=").replace("export ",""),
 slice(source,"const datedFacts=","function evidence(item)"),
 slice(ui,"export const referenceKinds=","// Reserved angle brackets").replaceAll("export ",""),
 source.match(/^  const articleLabel=.*;$/m)[0]
].join("\n");
const content=source.match(/^    const content=\[badge\(item\),node\("strong","",[^\n]+;/m)?.[0];
const heading=source.match(/const title=node\("h3","",[^\n]*?\),intro=node\("div","kb-intro"\);/)?.[0];
assert.ok(content&&heading,"actual current card and detail title expressions");
const marks=slice(source,"    const marks=identitySuffixes(cards,","    for(const {id,card,parts} of cards)");
const node=(tag,cls,textContent="")=>({tag,cls,textContent,classList:{contains:name=>name===cls}});
const badge=()=>({textContent:"StudioGuide",children:[{textContent:"Studio"},{textContent:"Guide"}],classList:{contains:()=>false}});
const project=Function("node","badge",shared+`\nreturn items=>{
 const cards=items.map(item=>{
   ${content}
   ${heading}
   const parts=content.filter(el=>!el.classList.contains("kb-summary")).map(el=>el.textContent);
   return {id:item.key,card:{firstElementChild:content[0]},parts,heading:title.textContent};
 });
 ${marks}
 return cards.map(({id,card,parts,heading})=>({id,title:parts[1],heading,mark:marks.get(id),
   accessible:articleLabel(card,parts,marks.get(id))}));
};`)(node,badge);
const guide=(id,title,kind="guide")=>Object.freeze({key:kind==="guide"?"guide:"+id+":1":"knowledge:"+id,kind,title,
 summary:"Fictional guide summary",scope:"Studio",byline:"Fictional reader",timestamp:1800000000,release:""});
const invisible=["\u2800","\u200b","\u115f","\u1160"];
const ordinary=["Café","\u2800Café\u2800","회의","Guide","Untitled public reference"];
test("Legally blank guide title receives a safe heading without changing the authored source or exact key",()=>{
 for(const [i,title] of [...invisible,...ordinary].entries()){
  const row=guide(i+1,title),before=JSON.stringify(row),[drawn]=project([row]);
  const expected=i<invisible.length?"Guide":title;
  assert.equal(drawn.title,expected,JSON.stringify(title));
  assert.equal(drawn.heading,expected,JSON.stringify(title));
  assert.equal(drawn.id,row.key);assert.equal(drawn.mark,undefined);
  assert.ok(drawn.accessible.startsWith(expected+" · "),drawn.accessible);
  // A single guide uses only the same public heading as the existing kind
  // badge; do not expose an extra identity marker or insert source bytes.
  assert.ok(!drawn.title.includes(row.key)&&!drawn.heading.includes(row.key));
  assert.equal(JSON.stringify(row),before);
 }
});
test("An authored Guide label and blank Guide fallback remain distinct only at the existing collision boundary",()=>{
 const items=[guide(21,"\u2800"),guide(22,"Guide"),guide(23,"\u200b"),guide(24,"Café")];
 const result=project(items);
 assert.deepEqual(result.map(r=>r.title),["Guide","Guide","Guide","Café"]);
 assert.deepEqual(result.map(r=>r.heading),["Guide","Guide","Guide","Café"]);
 assert.deepEqual(result.map(r=>r.mark),[items[0].key,items[1].key,items[2].key,undefined]);
 assert.equal(new Set(result.map(r=>r.accessible)).size,result.length);
 assert.deepEqual(items.map(r=>r.title),["\u2800","Guide","\u200b","Café"]);
});
test("Note titles retain readable text and exact identity",()=>{
 for(const [title,expected] of [["Fictional note","Fictional note"],["\u2800","Note"],["\u200b","Note"]]){
  const item=guide(5,title,"note"),[drawn]=project([item]);
  assert.equal(drawn.title,expected);assert.equal(drawn.heading,expected);assert.equal(drawn.id,item.key);
  assert.equal(item.title,title);assert.equal(drawn.mark,undefined);
 }
 assert.ok(source.includes("b.dataset.item=item.key;b.dataset.page=page;"));
});
test("Note and field report fallback collisions retain distinct exact keys",()=>{
 for(const [family,scope,title] of [["report","Field report","Field report"],["note","Studio","Note"]]){
  const items=["\u2800",title,"\u2800Café"].map((value,i)=>Object.freeze({
   ...guide(i+1,value,"note"),scope,key:family+":"+(i+1)}));
  const result=project(items);
  assert.deepEqual(result.map(r=>r.title),[title,title,items[2].title]);
  assert.deepEqual(result.map(r=>r.heading),[title,title,items[2].title]);
  assert.deepEqual(result.map(r=>r.mark),[items[0].key,items[1].key,undefined]);
  assert.equal(new Set(result.map(r=>r.accessible)).size,3);
 }
});
