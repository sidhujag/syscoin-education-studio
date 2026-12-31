// Pure fictional percent presentation only. Never imports or mounts Learning.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {test}=require("node:test");
const source=fs.readFileSync(path.join(__dirname,"../portal/learning.js"),"utf8");
const displaySource=source.slice(source.indexOf("function quantityFormatter("),source.indexOf("function micros("));
const make=new Function("Intl",displaySource+"\nreturn quantityFormatter;");
const drawSource=source.slice(source.indexOf("  const current=[],history=[],quantity=quantityFormatter();",source.indexOf("function studies(")),source.indexOf("  let index=0;",source.indexOf("function studies(")));
assert.match(drawSource,/study\(item,people,ask,commit,now,quantity(?:,coordinator)?\)/);
assert.match(source,/quantity\(item\.baseline\)/);
assert.match(source,/quantity\(item\.observed\)/);
// Extract only the synchronous presentation loop, using a pure study stub.
const makeDraw=new Function("quantityFormatter","study","return function(data,people,ask,commit,now){"+drawSource+"\nreturn {current,history};};");
const locales=["en-US","en-CA","fr-FR","de-DE","es-ES","ar-EG","he-IL","hi-IN","ja-JP","zh-Hans","fa-IR","sv-SE"];
const counts=[
  null,{}, {numerator:0,denominator:0},{numerator:0,denominator:1},{numerator:1,denominator:1},
  {numerator:1,denominator:10001},{numerator:1,denominator:10000},{numerator:9999,denominator:10000},
  {numerator:10000,denominator:10001},{numerator:1,denominator:3},{numerator:2,denominator:3},
  {numerator:Number.MAX_SAFE_INTEGER-1,denominator:Number.MAX_SAFE_INTEGER},
  {numerator:1,denominator:Number.MAX_SAFE_INTEGER},{numerator:Number.MAX_SAFE_INTEGER,denominator:Number.MAX_SAFE_INTEGER},
  {numerator:9007199254740989,denominator:9007199254740990},
  {numerator:9007199254740944,denominator:9007199254740944},
  {numerator:362539770003285,denominator:9007199254740000},
  {numerator:8644659484736715,denominator:9007199254740000},
  {numerator:161,denominator:4000}
];
for(let i=counts.length;i<200;i++){const denominator=i*37+1;counts.push({numerator:(i*137)%denominator,denominator});}
function expectedLabel(data,locale){
  if(!data||!data.denominator)return "No sample";
  const format=value=>value.toLocaleString(locale,{maximumFractionDigits:2});
  // Exact integer comparisons keep the oracle independent of percent rounding.
  const numerator=BigInt(data.numerator),denominator=BigInt(data.denominator),missing=denominator-numerator;
  const scaled=numerator*10000n,whole=scaled/denominator,rem=scaled%denominator;
  const percent=Number(whole+(rem*2n>=denominator?1n:0n))/100;
  const rate=numerator>0n&&numerator*10000n<denominator?"<"+format(0.01):
    missing>0n&&missing*10000n<denominator?">"+format(99.99):format(percent);
  return data.numerator+" of "+data.denominator+" ("+rate+"%)";
}
for(const locale of locales)test("Quantity display parity and one formatter per draw "+locale,()=>{
  let constructions=0,activeLocale=locale;
  const NumberFormat=function(requested,options){
    assert.equal(requested,undefined);
    assert.deepEqual(options,{maximumFractionDigits:2});
    constructions++;
    return new Intl.NumberFormat(activeLocale,options);
  };
  const quantityFormatter=make({NumberFormat});
  const first=quantityFormatter();
  for(const data of [null,{},counts[2]])assert.equal(first(data),"No sample");
  assert.equal(constructions,0,"No real sample should allocate a formatter");
  const draw=makeDraw(quantityFormatter,(item,_people,_ask,_commit,_now,quantity)=>[quantity(item.baseline),quantity(item.observed)]);
  const people=new Map();
  assert.deepEqual(draw({studies:[]},people,null,null,null),{current:[],history:[]});
  const empty=draw({studies:[{status:"running",baseline:null,observed:{denominator:0}}]},people,null,null,null);
  assert.deepEqual(empty.current,[["No sample","No sample"]]);
  assert.equal(constructions,0,"Empty and no-sample draws construct no formatter");
  const studies=Array.from({length:100},(_,i)=>({status:i%2?"complete":"running",baseline:counts[2*i],observed:counts[2*i+1]}));
  const page=draw({studies},people,null,null,null);
  const labels=items=>items.map(item=>[expectedLabel(item.baseline,locale),expectedLabel(item.observed,locale)]);
  assert.deepEqual(page.current,labels(studies.filter(item=>item.status==="running")));
  assert.deepEqual(page.history,labels(studies.filter(item=>item.status==="complete")));
  assert.equal(constructions,1,"At most one number formatter serves 200 displayed quantities");
  activeLocale="de-DE";
  const nextPair={numerator:1,denominator:3};
  const second=draw({studies:[{status:"running",baseline:nextPair,observed:nextPair}]},people,null,null,null);
  assert.deepEqual(second.current,[[expectedLabel(nextPair,activeLocale),expectedLabel(nextPair,activeLocale)]]);
  assert.equal(constructions,2,"A fresh draw obtains its own locale");
});
