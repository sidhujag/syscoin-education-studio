// Exact public prose projection in Node and Python; fictional links, no browser or requests.
const {test}=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path"),{spawnSync}=require("node:child_process");
const root=path.resolve(__dirname,".."),source=fs.readFileSync(path.join(root,"portal/ui.js"),"utf8");
const take=(a,b)=>{const i=source.indexOf(a),j=source.indexOf(b,i);assert.ok(i>=0&&j>i);return source.slice(i,j);};
const segmenter=source.match(/^const displaySegmenter=.*$/m)?.[0];
assert.ok(segmenter);
class Element{constructor(tag){this.tag=tag;this.parts=[];this.textContent="";}append(...parts){this.parts.push(...parts);}}
const document={createElement:tag=>new Element(tag)};
const start=source.indexOf("export function graphemeBudget("),end=source.indexOf("\n}",source.indexOf("export function answerWithSources("));
assert.ok(start>=0&&end>start);
const definitions=segmenter+"\n"+take("export function node(","// Presentation only:")+"\n"+source.slice(start,end+2);
const project=Function("document",definitions.replaceAll("export function","function")+"\nreturn answerWithSources;")(document);
const python=String.raw`import ast,collections,json,re,sys,unicodedata,urllib.parse
from pathlib import Path
def audit(event,args):
    if event in {"socket.connect","socket.bind","socket.getaddrinfo","socket.gethostbyname","socket.gethostbyaddr","subprocess.Popen","os.system","sqlite3.connect"}:
        raise RuntimeError("Unexpected external operation")
sys.addaudithook(audit)
path=Path("studio/cloud_thread_files.py")
nodes=[n for n in ast.parse(path.read_text()).body if
       isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id in ("_URL","_OPEN") for t in n.targets)
       or isinstance(n,ast.FunctionDef) and n.name=="_links"]
scope=dict(Counter=collections.Counter,re=re,unicodedata=unicodedata,urlsplit=urllib.parse.urlsplit)
exec(compile(ast.Module(body=nodes,type_ignores=[]),str(path),"exec"),scope)
print(json.dumps([scope["_links"](text) for text in json.load(sys.stdin)],ensure_ascii=False))`;
const url="https://example.invalid/lesson",other="https://example.invalid/next",exact=url+"?q=ماذا؟";
const cases=(()=>{
 const separators=[" ","\t","\n","\r","\r\n","\u00a0","\u1680","\u2000","\u2003","\u200a","\u2028","\u2029","\u202f","\u205f","\u3000","\u0085","\ufeff"];
 const cases=separators.flatMap(s=>[
  ["Read "+url+s+"next",[url]],
  ["راجع "+url+"؟"+s+"ثم "+other+"۔",[url,other]]
 ]);
 for(const mark of [".",";","?","。","、","！","”",")","،","؛","؟","۔"])
  cases.push(["Read "+url+mark+" next",[url]]);
 for(const s of ["\u0085","\ufeff"]){
  cases.push([s+url,[url]],[url+s,[url]],[s+url+s,[url]],[url+s+other,[url,other]],
   ["<"+exact+">"+s+other,[exact,other]],["Read "+url+"(part)."+s+other,[url+"(part)",other]]);
 }
 for(const raw of [url,other,url+"/%C2%85",url+"/%EF%BB%BF",url+"/part(lesson)",url+"?q=أ،ب"])
  cases.push([raw,[raw]]);
 cases.push(["Read <"+exact+"> next",[exact]],["See ("+url+"(part)).",[url+"(part)"]],
  ["Read abc+"+url+" next",[]],["No source here.",[]]);
 return cases;
})();
test("Public prose links preserve punctuation, copied whitespace and literal text",()=>{
 for(const [text,expected] of cases){
  const result=project(text);
  assert.equal(result.parts.map(x=>typeof x==="string"?x:x.textContent).join(""),text);
  assert.deepEqual(result.parts.filter(x=>x instanceof Element).map(a=>({text:a.textContent,href:a.href,target:a.target,rel:a.rel})),
   expected.map(link=>({text:link,href:new URL(link).href,target:"_blank",rel:"noopener noreferrer"})),JSON.stringify(text));
 }
});
test("Shared Links extracts the same public destinations",()=>{
 const backend=spawnSync(process.env.PYTHON||"python3",["-c",python],{cwd:root,input:JSON.stringify(cases.map(([text])=>text)),encoding:"utf8"});
 assert.equal(backend.status,0,backend.stderr);
 const links=JSON.parse(backend.stdout);
 assert.equal(links.length,cases.length);
 for(const [i,[text,expected]] of cases.entries())assert.deepEqual(links[i],expected,JSON.stringify(text));
});
