// Inert fictional paragraphs only; no app, records, requests or actions.
const {test}=require("node:test"),assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path");
const source=fs.readFileSync(path.join(__dirname,"../portal/apps.js"),"utf8");
const start=source.indexOf("      // A summary can be a clipped copy"),end=source.indexOf("      if(typeof fields.example",start);
assert.ok(start>=0&&end>start);
const helper=source.match(/^  function articleParagraph\(value\)\{[\s\S]*?^  \}/m)?.[0];
assert.ok(helper,"Exact passive paragraph helper must be present");
const render=Function("node","summary","fields","row",helper+"\n"+source.slice(start,end));
// Minimal inert text-node model: execute the actual paragraph helper, including
// its nested span nodes and literal LF separators, rather than mocking it.
function node(tag,cls,text){
  return {tag,children:text==null?[]:[String(text)],append(...children){this.children.push(...children);},
    get textContent(){return this.children.map(child=>typeof child==="string"?child:child.textContent).join("");}};
}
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
  ["different word","Alpha","Alphabet soup",true],
  ["different route","Route 7","Route 72 is suspended. Use Route 7 instead.",true],
  ["different amount","Fare $1","Fare $1.50 applies to long journeys.",true],
  ["unbroken text","西口","西口線は休止します。",true],
  ["clipped inside word","Alph…","Alphabet soup",false],
  ["literal ellipsis","Waiting…","Waiting",true],
  ["standalone ellipsis","…","Service resumes today.",true],
  ["normalized line break","Platform 3","Platform\u00853",false],
  ["clipped after line break","Platform 3…","Platform\u00853 is closed.",false],
  ["normalized separators","One Two","\x1cOne\x1d\x1eTwo\x1f",false],
  ["preserved edge character","\ufeffOne Two","\ufeffOne\nTwo",false],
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
  render(node,item.summary,{body:item.body},{append(...nodes){paragraphs.push(...nodes.map(n=>({tag:n.tag,text:n.textContent})));}});
  assert.deepEqual(paragraphs,(show?[summary,body]:[body]).map(text=>({tag:"p",text})));
  assert.deepEqual(item,{summary,body});
});
