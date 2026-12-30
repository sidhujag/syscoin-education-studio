// Exact shared trim helper, pure text only (no DOM, provider or operation).
const assert=require("node:assert/strict"),{test}=require("node:test");
const {pathToFileURL}=require("node:url"),path=require("node:path");
const modulePath=pathToFileURL(path.join(__dirname,"../portal/ui.js")).href;
const helper=()=>import(modulePath).then(m=>m.trimUnicodeWhitespace);
const spaces="\u0009\u000a\u000b\u000c\u000d\u0020\u0085\u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000";
test("Shared Unicode trim preserves meaningful text and Python-compatible edges",async()=>{
  const trim=await helper(),value="\ufeff𠀀e\u0301\u0085 \ufeff";
  assert.equal(trim(""),"");
  assert.equal(trim(spaces),"");
  for(const left of ["",...spaces,spaces])for(const right of ["",...spaces,spaces])
    assert.equal(trim(left+value+right),value);
  // Raw controls are still rejected before this helper at the input boundary.
  for(const meaningful of ["\ufeff","\u200b","\u180e","\u001c","\u001d","\u001e","\u001f","𠀀"])
    assert.equal(trim(spaces+meaningful+spaces),meaningful);
});
test("Interior whitespace is neither altered nor scanned as an edge",async()=>{
  const trim=await helper(),interior="A"+"\u0085 ".repeat(250000)+"𠀀";
  assert.equal(trim(interior),interior);
  // Observe the actual helper's indexed reads, not machine-dependent timing.
  // A string-like probe allows the same length, indexing and slice operations.
  const check=(raw,expected,max)=>{
    let reads=0;
    const observed=new Proxy({length:raw.length,slice:(start,end)=>raw.slice(start,end)},{get(target,key){
      if(typeof key==="string"&&/^\d+$/.test(key)){reads++;return raw[Number(key)];}
      return target[key];
    }});
    assert.equal(trim(observed),expected);assert.ok(reads<=max,reads+" edge reads");
  };
  check(interior,interior,2);
  check(spaces+interior+spaces,interior,2*spaces.length+2);
  check(spaces.repeat(100), "",spaces.length*100);
});
