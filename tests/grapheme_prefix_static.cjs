const {test}=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const source=fs.readFileSync(path.join(__dirname,"../portal/ui.js"),"utf8");
const code=source.match(/const displaySegmenter=[\s\S]*?\nexport function graphemePrefix\([\s\S]*?\n}/)[0].replace("export ","");
const load=Intl=>new Function("Intl",code+"\nreturn graphemePrefix;")(Intl);
const segmenter=new Intl.Segmenter(undefined,{granularity:"grapheme"});
const samples=["","normal ASCII","AB\r\nC","\r\n","\n\r","é","e\u0301","👩‍👩‍👦","𐐀","一二","x\r\n👩‍👩‍👦y"];
test("grapheme count includes CRLF as one",()=>{
  const prefix=load(Intl);
  for(const value of samples)for(let n=1;n<=9;n++){
    const expected=[...segmenter.segment(value)].slice(0,n).map(x=>x.segment).join("");
    assert.equal(prefix(value,n),expected,JSON.stringify([value,n]));
  }
});
test("zero grapheme count always yields empty",()=>{
  const prefix=load(Intl);for(const value of samples)assert.equal(prefix(value,0),"",JSON.stringify(value));
});
test("no-Segmenter fallback keeps positive codepoint behavior",()=>{
  const prefix=load({});
  for(const value of samples)for(let n=0;n<=9;n++)assert.equal(prefix(value,n),[...value].slice(0,n).join(""));
});
