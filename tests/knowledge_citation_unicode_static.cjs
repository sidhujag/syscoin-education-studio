// Inert native DOM projection of fictional citation text only.
// No application, actual messages, lookup, source request, or activated control.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {test,before,after}=require("node:test");
const {chromium}=require("playwright-core");
const portal=path.join(__dirname,"../portal");
const data=text=>"data:text/javascript;base64,"+Buffer.from(text,"utf8").toString("base64");
const ui=data(fs.readFileSync(path.join(portal,"ui.js"),"utf8"));
const source=fs.readFileSync(path.join(portal,"knowledge.js"),"utf8");
const knowledge=data(source.replace('from "./ui.js"','from "'+ui+'"'));
const letters=n=>Array.from({length:n},(_,i)=>String.fromCodePoint(0x20000+i)).join("");
let browser;
before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
for(const width of [320,1180])test("Knowledge static citation title uses Unicode codepoints at "+width,async t=>{
  const page=await browser.newPage({viewport:{width,height:760},offline:true,serviceWorkers:"block"});
  t.after(()=>page.close());
  const requests=[];await page.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  await page.setContent('<!doctype html><html lang="en"><p id="reference"></p></html>');
  // A current ordinary note title is limited to 125 codepoints by the backend.
  // CJK extension B letters are valid single codepoints, each two UTF-16 units.
  const cases=[
    {title:"漢".repeat(125),key:"knowledge:17"},
    {title:letters(120),key:"knowledge:18"},
    {title:letters(121),key:"knowledge:19"},
    {title:letters(125),key:"knowledge:20"},
    {title:"Example 🧪 method",key:"method:21",revision:" · Revision 3"}
  ];
  const controls=["A reference knowledge:20 · "+letters(125),
    "knowledge:0 · Example",
    "knowledge:20 · "+"漢".repeat(241),
    "knowledge:20 · "+letters(241),
    "knowledge:20 · "];
  const result=await page.evaluate(async({knowledge,cases,controls})=>{
    const {linkReferences}=await import(knowledge),box=document.getElementById("reference");
    const never=()=>{throw Error("A static citation must not be activated.");};
    function project(text){
      box.textContent=text;linkReferences(box,never);
      return {text:box.textContent,buttons:[...box.querySelectorAll("button")].map(b=>({text:b.textContent,title:b.title,label:b.getAttribute("aria-label"),type:b.type}))};
    }
    return {cases:cases.map(c=>project(c.key+" · "+c.title+(c.revision||""))),
      controls:controls.map(project),
      paragraph:project("Before\nknowledge:20 · "+cases[3].title+"\nAfter")};
  },{knowledge,cases,controls});
  for(let i=0;i<cases.length;i++){
    const c=cases[i],line=c.key+" · "+c.title+(c.revision||"");
    assert.deepEqual(result.cases[i],{text:c.title,buttons:[{text:c.title,title:line,label:"Open knowledge · "+line,type:"button"}]});
  }
  assert.deepEqual(result.controls,controls.map(text=>({text,buttons:[]})));
  const title=cases[3].title,line="knowledge:20 · "+title;
  assert.deepEqual(result.paragraph,{text:"Before\n"+title+"\nAfter",buttons:[{text:title,title:line,label:"Open knowledge · "+line,type:"button"}]});
  assert.deepEqual(requests,[]);
});
