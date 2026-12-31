// Pure fictional prepared search predicates, no directory read or action.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {test}=require("node:test"),portal=path.resolve(__dirname,"../portal"),read=name=>fs.readFileSync(path.join(portal,name),"utf8"),source=read("ui.js");
const ui=import("data:text/javascript;base64,"+Buffer.from(source).toString("base64"));
const rows=Array.from({length:1000},(_,i)=>({id:"fictional:"+i,
  name:["École d’Art","E\u0301cole d'Art","ميرا","漢字","🧪 Sample","Reader"][i%6]+ " "+i,role:i%3?"Reviewer":"Engineer",sector:i%2?"studio":"Research"}));
const trimmed=s=>s.replace(/^\p{White_Space}+|\p{White_Space}+$/gu,"");
const reference=({memberSearchText,departmentName})=>(p,term)=>{
  const query=trimmed(term);
  if(query===p.id||typeof term==="string"&&query==="")return true;
  const searchable=memberSearchText([p.name,p.role,departmentName(p.sector)].join(" "));
  return trimmed(memberSearchText(term)).split(/\p{White_Space}+/u).every(word=>searchable.includes(word));
};
test("Prepared queries preserve exact order, object identity, blank/ID priority and multilingual results",async()=>{
  const helpers=await ui,{memberMatcher,matchesMember}=helpers,original=reference(helpers);
  const extra=[{id:"",name:"",role:null,sector:undefined},{id:"fictional:999",name:"Other label",role:"",sector:""}];
  const people=[...rows,...extra];
  for(const term of [""," \uFEFF ","\u200b","\u2800","\u0301","École d’Art Reviewer","d'art","d’Art","同じ","ميرا","漢字","🧪",
    "Research reader","fictional:999"," fictional:999 ","FICTIONAL:999","no match","École   0",new String(""),new String("école")]){
    const expected=people.filter(p=>original(p,term));
    for(const actual of [people.filter(memberMatcher(term)),people.filter(p=>matchesMember(p,term))]){
      assert.equal(actual.length,expected.length,String(term));actual.forEach((p,i)=>assert.strictEqual(p,expected[i]));
    }
  }
  for(const term of [null,undefined,0,[],{}, {trim:()=>""}]){
    assert.throws(()=>original(people[0],term),TypeError);
    assert.throws(()=>matchesMember(people[0],term),TypeError);
  }
  assert.throws(()=>matchesMember(null,""),TypeError);
});
test("One lazy term normalization per traversal; exact ID and empty term never read display fields",async()=>{
  const {memberSearchText,departmentName,trimUnicodeWhitespace}=await ui;
  const start=source.indexOf("// Prepare one query per list traversal"),end=source.indexOf("// Keep the first eight display matches");
  const definition=(start>=0?source.slice(start,end):source.match(/export function matchesMember\(p,term\)\{[\s\S]*?\n\}/)[0]).replaceAll("export function","function");
  const term="École d’Art Reviewer",logs=[];
  const prepare=Function("memberSearchText","departmentName","trimUnicodeWhitespace",definition+
    ";return typeof memberMatcher==='function'?memberMatcher:(query=>p=>matchesMember(p,query));")(
      value=>{logs.push(value===term?"term":"display");return memberSearchText(value);},departmentName,trimUnicodeWhitespace);
  const exact={id:term,get name(){throw Error("Unexpected display read")}},blank={id:"blank",get name(){throw Error("Unexpected display read")}};
  const match=prepare(term);assert.equal(match(exact),true);assert.equal(prepare("  ")(blank),true);assert.deepEqual(logs,[]);
  const first={get id(){logs.push("id");return "one";},get name(){logs.push("name");return "École d'Art";},
    get role(){logs.push("role");return "Reviewer";},get sector(){logs.push("sector");return "studio";}};
  assert.equal(match(first),true);assert.equal(match(first),true);
  assert.deepEqual(logs,["id","name","role","sector","display","term","id","name","role","sector","display"]);
  logs.length=0;rows.filter(match);
  assert.equal(logs.filter(x=>x==="term").length,0,"prepared query stays local to this traversal");
  logs.length=0;rows.filter(prepare(term));assert.equal(logs.filter(x=>x==="term").length,1);
});
test("Prepared terms are independent and direct call order remains exact",async()=>{
  const helpers=await ui,{memberMatcher,matchesMember}=helpers,original=reference(helpers);
  const a=memberMatcher("Alpha"),b=memberMatcher("Beta");
  const person={id:"one",name:"Alpha",role:"",sector:""};
  assert.equal(a(person),true);assert.equal(b(person),false);person.name="Beta";
  assert.equal(a(person),false);assert.equal(b(person),true);
  for(const exact of [false,true])for(const matcher of [original,matchesMember]){
    const log=[],term=new String(exact?" one ":"Beta");
    term.normalize=form=>{log.push("normalize:"+form);return String(term).normalize(form);};
    const p={get id(){log.push("id");return "one";},get name(){log.push("name");return "Beta";},
      get role(){log.push("role");return "";},get sector(){log.push("sector");return "";}};
    assert.equal(matcher(p,term),true);
    assert.deepEqual(log,exact?["id"]:["id","name","role","sector","normalize:NFKD"]);
  }
});
test("Actual high-volume list callbacks prepare once per current term",()=>{
  assert.match(read("app.js"),/const matches=memberMatcher\(term\),people=team.filter\(p=>\(.*?\)&&matches\(p\)\);/);
  assert.match(read("groups.js"),/\.filter\(memberMatcher\(term\)\)/);
  assert.match(read("chat-nav.js"),/const term=searchText\(\),problem=searchProblem\(term\),matches=memberMatcher\(term\);/);
  assert.match(read("participants.js"),/members=overview.members.filter\(memberMatcher\(term\)\)/);
  assert.match(source,/\(match\?\?=memberMatcher\(term\)\)\(person\)/);
});

test("Discovery matches Unicode casefold aliases without changing raw name or title normalization",async()=>{
  const {memberMatcher,memberSearchText}=await ui;
  const aliases=[["Straße","STRASSE"],["Νίκος","Νίκοσ"],["ᎠᏰ","ꭰᏸ"],["ᲀ","в"],["ᲁ","д"],["ᲂ","о"],["ᲃ","с"],["ᲄ","т"],["ᲅ","т"],["ᲆ","ъ"],["ᲇ","ѣ"],["ᲈ","ꙋ"]];
  for(const pair of aliases)for(const [name,query] of [pair,pair.slice().reverse()]){
    const person=Object.freeze({id:"exact-agent",name:"A"+name+"Z",role:"Reader",sector:"studio"});
    assert.equal(memberMatcher("A"+query+"Z")(person),true,JSON.stringify({name,query}));
    assert.equal(memberMatcher("A"+query+"Z missing")(person),false);
    assert.equal(memberMatcher("exact-agent")(person),true);
    assert.equal(person.name,"A"+name+"Z");
  }
  assert.equal(memberMatcher("Isik")({id:"tr",name:"Işık",role:"Reader",sector:"studio"}),false);
  assert.equal(memberMatcher("Işık")({id:"tr",name:"Işık",role:"Reader",sector:"studio"}),true);
  assert.equal(memberSearchText("Straße"),"straße");
  assert.notEqual(memberSearchText("ᲀ"),memberSearchText("в"));
});


test("All member discovery uses Unicode whitespace and preserves significant markers",async()=>{
  const {memberMatcher}=await ui,marker="\ufeff",nel="\u0085",people=[
    {id:"alex",name:"Alex Reed",role:"Reader",sector:"studio"},
    {id:"marked",name:marker+"Marked reader",role:"Reader",sector:"studio"}
  ];
  const matched=term=>people.filter(memberMatcher(term)).map(p=>p.id);
  assert.deepEqual(matched(marker),["marked"]);
  assert.deepEqual(matched(marker+"Marked"),["marked"]);
  assert.deepEqual(matched("Alex"+nel+"Reed"),["alex"]);
  assert.deepEqual(matched(nel),["alex","marked"]);
  assert.deepEqual(matched(nel+"alex"+nel),["alex"]);
  assert.deepEqual(matched(marker+"alex"),[]);
  assert.deepEqual(matched("Alex"+marker+"Reed"),[]);
  assert.deepEqual(matched(nel+"alex"+marker),[]);
});
