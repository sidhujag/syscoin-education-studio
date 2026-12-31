// Pure fictional display labels only; no directory access, UI or activity.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {test}=require("node:test");
const ui=fs.readFileSync(path.join(__dirname,"../portal/ui.js"),"utf8");
const source=ui.match(/export function trimUnicodeWhitespace\([\s\S]*?\n\}/)[0].replace("export ","")+"\n"+
  ui.match(/^export const departmentName=.*$/m)[0].replace("export ","")+"\n"+
  ui.match(/^export const memberSearchText=.*$/m)[0].replace("export ","")+"\n"+
  ui.slice(ui.indexOf("// Prepare one query per list traversal"),ui.indexOf("// Keep the first eight display matches")).replaceAll("export function","function");
const {match,prepare}=Function(source+"\nreturn {match:matchesMember,prepare:memberMatcher};")();
const picker=ui.match(/function memberOptions\(people,term\)\{[\s\S]*?\n\}/)[0];
const select=Function("memberMatcher",picker+"\nreturn memberOptions;")(prepare);
const old=(people,term)=>[...people].filter(p=>p.id.toLowerCase().includes(term.toLowerCase())||match(p,term))
 .sort((a,b)=>Number(b.id===term)-Number(a.id===term)).slice(0,8);
const people=Array.from({length:1000},(_,i)=>({id:"fiction-"+i,name:["École","E\u0301cole","O’Neil","ميرا","漢字","🧪 Example","Mira"][i%7]+" Sample "+i,
 role:["Analyst","Engineer","Reviewer"][i%3],sector:i%2?"studio":"engineering"}));
test("Bounded picker preserves exact order, source objects and multilingual match semantics",()=>{
 const terms=["","fiction","sample","engineer","reviewer","coordination","analyst studio","école","E\u0301cole","ecole","o'neil","O’Neil","ميرا","漢字","🧪","Sample 99","nothing matches","fiction-999","FICTION-999","fiction-9","fiction-0","  sample  "].map(t=>t.trim());
 const rows=[[],people,people.slice().reverse(),[...people,...Array.from({length:11},(_,i)=>({...people[i],id:"fiction-999"}))]];
 for(const list of rows)for(const term of [...terms,...Array.from({length:33},(_,i)=>"fiction-"+Math.floor(i*999/32))]){
  const expected=old(list,term),actual=select(list,term);
  assert.equal(actual.length,expected.length);
  for(const [i,row] of actual.entries())assert.equal(row,expected[i],term);
 }
});
test("Broad search only checks enough ordinary matches and still finds late exact ID",()=>{
 let calls=0;const count=Function("memberMatcher",picker+"\nreturn memberOptions;")(term=>{const match=prepare(term);return p=>{calls++;return match(p);};});
 const selection=count(people,"sample");assert.deepEqual(selection,old(people,"sample"));assert.equal(calls,8);
 calls=0;const late={id:"sample",name:"Exact label",role:"",sector:"studio"};
 assert.deepEqual(count([...people,late],"sample"),old([...people,late],"sample"));assert.equal(calls,8);
});
