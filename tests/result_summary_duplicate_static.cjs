// Inert fictional paragraphs only; no app, records, requests or actions.
const {test}=require("node:test"),assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path");
const source=fs.readFileSync(path.join(__dirname,"../portal/apps.js"),"utf8");
const start=source.indexOf("      // A summary can be a clipped copy"),end=source.indexOf("      if(typeof fields.example",start);
assert.ok(start>=0&&end>start);
const render=Function("node","summary","fields","row",source.slice(start,end));
const examples=[
  ["LF","Alpha\nBeta"],["CRLF","Alpha\r\nBeta"],["tab","Alpha\tBeta"],
  ["paragraph separator","Alpha\u2029Beta"],["line separator","Alpha\u2028Beta"],
  ["NBSP","Alpha\u00a0Beta"],["repeated space","Alpha  Beta"],["edge spaces","  Alpha Beta  "],
  ["ordinary","Alpha Beta"],["NEL","Alpha\u0085Beta"],["multilingual","العربية!\nשלום?"]
];
const cases=[
  ...examples.map(([name,text])=>["exact "+name,text,text,false]),
  ["clipped normalized copy","Alpha Beta…","Alpha\nBeta Gamma",false],
  ["ordinary prefix","Alpha","Alpha Beta",false],
  ["normalized summary","Alpha Beta","Alpha\tBeta",false],
  ["distinct abstract","An overview with context","Alpha\nBeta",true],
  ["distinct multilingual","مقدمة!","العربية!\nשלום?",true],
  ["distinct whitespace and text","Alpha\nBeta!","Alpha Beta?",true],
  ["distinct tail","Beta","Alpha Beta",true],
  ["distinct literal markup","<em>Abstract</em>","<em>Body</em>",true],
  ["distinct combining","Café, overview","Cafe\u0301 with details",true]
];
for(const [name,summary,body,show] of cases)test(name,()=>{
  const paragraphs=[],item=Object.freeze({summary,body});
  render((tag,cls,text)=>({tag,text}),item.summary,{body:item.body},{append(...nodes){paragraphs.push(...nodes);}});
  assert.deepEqual(paragraphs,(show?[summary,body]:[body]).map(text=>({tag:"p",text})));
  assert.deepEqual(item,{summary,body});
});
