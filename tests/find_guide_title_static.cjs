// Isolated public Find display expressions using deliberately fictional guide
// captions. No query, application, callbacks, actual records or lookup.
const {test}=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const get=file=>fs.readFileSync(path.join(__dirname,"../portal",file),"utf8"),apps=get("apps.js"),ui=get("ui.js");
function take(text,start,end){const a=text.indexOf(start),b=text.indexOf(end,a);assert.ok(a>=0&&b>a);return text.slice(a,b);}
function unique(text,re){const rows=[...text.matchAll(re)];assert.equal(rows.length,1,String(re));return rows[0][1];}
const pure=[
  unique(ui,/^(export const line=.*;)$/gm).replace("export ",""),
  take(ui,"export const visibleName=","// Reserve complete rendered labels").replace("export ",""),
  take(ui,"export function identitySuffixes(","// Keep readable schema keys").replace("export ",""),
  unique(ui,/^(export const authoredDisplayName=.*;)$/gm).replace("export ",""),
  take(ui,"export const referenceKinds=","// Reserved angle brackets").replaceAll("export ","")
].join("\n");
const row=unique(apps,/const result=row\((.+?),hit\.kind==="operation"/g);
const detail=unique(apps,/sourceLabel\(\{\.\.\.item,kind\},\{exactKnowledge:true\}\)\),heading\((.+)\)\);/g);
const generic=unique(apps,/const label=heading\((.+)\);/g);
const region=unique(apps,/body\.role="region";body\.ariaLabel=line\((.+),v\.referenceIdentity\);/g);
const project=Function("hit","item","v",pure+"\nreturn ["+row+","+detail+","+generic+",line("+region+",v.referenceIdentity)];");
const marks=Function("rows",pure+"\n"+take(apps,"      const context=row=>row.parts.slice(0,2);","      for(const {el,id} of rows){")+"\nreturn marks;");
const caption=(item,mark="")=>project(item,item,{referenceIdentity:mark});
for(const text of ["\u2800","\u200b","\u115f","\u1160"])test("Find fictional blank guide title "+text.codePointAt(0).toString(16),()=>{
  const item=Object.freeze({kind:"guide",id:"guide:1:1",title:text});
  assert.deepEqual(caption(item),["Guide","Guide","Guide","Guide"]);
  assert.deepEqual(caption(item,"Reference guide:1:1"),["Guide","Guide","Guide","Guide · Reference guide:1:1"]);
  assert.equal(item.title,text);
});
test("Find readable titles and unrelated kinds remain exact",()=>{
  for(const item of [{kind:"guide",title:"Guide"},{kind:"guide",title:"\u200b  دليل "},{kind:"person",title:"\u2800"},{kind:"app",title:"\u200b"},{kind:"note",title:"Plain note"}]){
    const title=item.title;assert.deepEqual(caption(Object.freeze(item)),[title,title,title,title]);
  }
});
test("Find uses the same title for each hit and its exact Knowledge response",()=>{
  for(const [kind,key,title] of [["solution","report:2","Field report"],["note","note:2","Note"],["method","method:2","Note"],["note","knowledge:2","Note"],["tool","tool:2","Tool"]]){
    const hit=Object.freeze({kind,title:"\u2800"}),item=Object.freeze({...hit,kind:kind==="solution"?"note":kind,key});
    assert.deepEqual(project(hit,item,{}),[title,title,title,title]);
    assert.equal(hit.title,item.title);
  }
  assert.deepEqual(caption({kind:"tool",skill:true,title:"\u200b"}),Array(4).fill("Skill"));
});
test("Find fallback colliding with an authored Guide retains exact display markers",()=>{
  const items=[Object.freeze({kind:"guide",id:"guide:1:1",title:"\u2800"}),Object.freeze({kind:"guide",id:"guide:2:1",title:"Guide"})];
  const rows=items.map(item=>({id:item.id,parts:["Guide · Public guide",caption(item)[0],"Same fictional summary"]}));
  const result=marks(rows);
  assert.deepEqual([...result],[["guide:1:1","Reference guide:1:1"],["guide:2:1","Reference guide:2:1"]]);
  for(const item of items)assert.equal(caption(item,result.get(item.id))[3],"Guide · Reference "+item.id);
});
test("Find guide fallback tolerates a missing or nonstring display title",()=>{
  for(const title of [undefined,null,17])assert.deepEqual(caption({kind:"guide",title}),["Guide","Guide","Guide","Guide"]);
});
