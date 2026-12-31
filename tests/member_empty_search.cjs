// Pure fictional member search; no application, requests, or selection.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {test}=require("node:test");
const source=fs.readFileSync(path.join(__dirname,"../portal/ui.js"));
const ui=import("data:text/javascript;base64,"+source.toString("base64"));
const fiction=n=>Array.from({length:n},(_,i)=>({id:`fiction-${i}`,name:i%5?`Person ${i}`:"École O’Neil",
  role:i%3?"Reader":"Engineer",sector:i%2?"studio":"Research"}));

test("Blank member search returns every row without normalizing display fields",async()=>{
  const {matchesMember}=await ui;
  const reads={name:0,role:0,sector:0};
  const rows=fiction(1000).map(row=>({id:row.id,
    get name(){reads.name++;return row.name;},get role(){reads.role++;return row.role;},get sector(){reads.sector++;return row.sector;}}));
  for(const query of ["","  ","\t\n\u00a0\u2003\u0085"]){
    assert.deepEqual(rows.filter(p=>matchesMember(p,query)),rows);
    assert.deepEqual(reads,{name:0,role:0,sector:0});
  }
  // A genuinely nonempty search still reads the exact same searchable fields.
  assert.ok(rows.filter(p=>matchesMember(p,"école engineer")).length>0);
  assert.deepEqual(reads,{name:1000,role:1000,sector:1000});
});

test("Exact reference and order match Unicode search for blank and nonblank terms",async()=>{
  const {matchesMember,memberSearchText,departmentName}=await ui;
  const trimmed=s=>s.replace(/^\p{White_Space}+|\p{White_Space}+$/gu,"");
  const reference=(p,term)=>{
    if(trimmed(term)===p.id)return true;
    const searchable=memberSearchText([p.name,p.role,departmentName(p.sector)].join(" "));
    return trimmed(memberSearchText(term)).split(/\p{White_Space}+/u).every(word=>searchable.includes(word));
  };
  const rows=[...fiction(1000),{id:"",name:"",role:null,sector:undefined},
    {id:"fiction-extra",name:"Case \u200b \u0301 Ａ",role:"",sector:""},
    {id:"fiction-999",name:"Different",role:"",sector:""}];
  for(const term of [""," ","\r\n\u00a0","\u2003","\ufeff","\u200b","\u200d","\u2060","\u2800","\u0301","\ufe0f", "Ａ", "école", "O'Neil engineer", "engineering", "coordination", " fiction-999 ", "fiction-extra", "no match",new String(""),new String("école")]){
    const expected=rows.filter(p=>reference(p,term)),actual=rows.filter(p=>matchesMember(p,term));
    assert.equal(actual.length,expected.length,JSON.stringify(term));
    actual.forEach((row,i)=>assert.strictEqual(row,expected[i]));
  }
  for(const term of [null,undefined,0,[],{}, {trim:()=>""}]){
    assert.throws(()=>reference(rows[0],term),TypeError);
    assert.throws(()=>matchesMember(rows[0],term),TypeError);
  }
  assert.throws(()=>matchesMember(null,""),TypeError);
});
