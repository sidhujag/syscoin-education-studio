// Detached native search field with the exact input validator and edit handler.
// A local recorder stands in for the read; no application or network is mounted.
const withReaderClientLeft=require("./support/reader_client_left.cjs");
const {test,before,after}=require("node:test");
const assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const {chromium,webkit}=require("playwright-core");
const read=name=>fs.readFileSync(path.join(__dirname,"../portal",name),"utf8");
const source=read("knowledge.js"),ui=read("ui.js"),html=read("index.html");
const input=html.match(/<input[^>]+id="knowledge-search"[^>]*>/)?.[0];
assert.ok(input&&!input.includes("maxlength"));
function block(text,start,end){
  const a=text.indexOf(start),b=text.indexOf(end,a);assert.ok(a>=0&&b>a);
  return text.slice(a,b);
}
const trim=block(ui,"export function trimUnicodeWhitespace", "\n// Enter acts immediately").replace("export ","");
const validation=block(source,"const searchText=()=>", "\n  const first=");
const edit=block(source,"function editSearch(event)", "\n  const firstResult=");
const placement=withReaderClientLeft(ui,(block(ui,"export function elementPlacement(target){","\n}\n")+"\n}").replace("export ",""));
assert.ok(placement.startsWith("function elementPlacement(target){")&&!placement.includes("\nexport "));
const reveal=block(source,"function revealSearch()","function toResults(");
const useW=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>browser=await (useW?webkit:chromium).launch(useW?{}:{executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
for(const width of [320,1180])test("Knowledge accepts complete copied citations and owner search bounds at "+width,async t=>{
  const p=await browser.newPage({viewport:{width,height:340},offline:true,serviceWorkers:"block"});t.after(()=>p.close());
  const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
  await p.clock.install();
  await p.setContent('<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1">'+input+'<output id="status"></output>');
  await p.addScriptTag({content:`${trim}\nconst search=document.getElementById("knowledge-search"),status=document.getElementById("status");
    let timer,composing=false;window.reads=[];window.inputs=[];
    function reset(){clearTimeout(timer);timer=null;}function load(){reads.push(searchText());}
    ${placement}\n${reveal}\n${validation}\n${edit}\nsearch.addEventListener("input",e=>inputs.push(e.isTrusted));`});
  const field=p.getByRole("searchbox",{name:"Search by title, topic or author: Knowledge",exact:true});
  const longTitle=String.fromCodePoint(0x20000).repeat(125),citation="knowledge:7 · "+longTitle;
  assert.equal([...citation].length,139);
  const accepted=["knowledge:7 · "+"漢".repeat(125),citation,String.fromCodePoint(0x20000).repeat(240),"\u3000"+"a".repeat(240)+"\u3000"];
  async function type(value){await field.focus();await p.keyboard.press("Control+A");await p.keyboard.insertText(value);await p.clock.runFor(160);assert.equal(await field.inputValue(),value);}
  for(const value of accepted){
    const expected=value.trim(),count=await p.evaluate(()=>reads.length);
    await type(value);
    assert.equal(await field.getAttribute("aria-invalid"),null);
    assert.deepEqual(await p.evaluate(()=>reads.slice(-1)),[expected]);
    assert.equal(await p.evaluate(()=>reads.length),count+1);
  }
  const count=await p.evaluate(()=>reads.length);
  await type("a".repeat(241));
  assert.equal(await field.getAttribute("aria-invalid"),"true");
  assert.equal(await p.locator("#status").textContent(),"Use up to 240 characters for knowledge search.");
  assert.equal(await p.evaluate(()=>reads.length),count);
  await type(citation);
  assert.equal(await field.getAttribute("aria-invalid"),null);
  assert.deepEqual(await p.evaluate(()=>reads.slice(-1)),[citation]);
  assert.ok(await p.evaluate(()=>inputs.length>=6&&inputs.every(Boolean)));
  assert.deepEqual(requests,[]);
});
