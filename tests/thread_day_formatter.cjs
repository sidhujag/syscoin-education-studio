// Pure fictional thread labels, no application, records, requests or actions.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {test}=require("node:test"),read=name=>fs.readFileSync(path.join(__dirname,"../portal",name+".js"),"utf8");
const ui=read("ui"),chat=read("chat");
const factory=ui.match(/export function shortTimeFormatter\(\)\{[\s\S]*?\n\}/)[0].replace("export ","");
const from=chat.indexOf("  function threadTime("),to=chat.indexOf("  function threadLink(",from);
assert.ok(from>=0&&to>from);
const source=chat.slice(from,to);
const make=Intl=>Function("Intl","statusText",factory+"\n"+source+"\nreturn {shortTimeFormatter,threadTime};")(
 Intl,(stamp,label)=>{if(stamp.textContent!==label)stamp.textContent=label;});
const timeOptions={hour:"numeric",minute:"2-digit"},dayOptions={month:"short",day:"numeric"};
const stamp=i=>({dataset:i%2?{threadEdited:"1"}:{},textContent:"",parentElement:{
 classList:{contains:name=>name==="thread-summary"},querySelector:()=>({textContent:(i+1)+" replies"}),dataset:{root:String(i+1)},ariaLabel:""}});
const now=new Date(Date.UTC(2026,11,30,12)),old=Array.from({length:100},(_,i)=>new Date(Date.UTC(2026,11,29-i,12,i%60)));
const expected=(date,today,i,locale=[])=>{
 const label=(i%2?"· Updated ":"· Last reply ")+(date.toDateString()===today?date.toLocaleTimeString(locale,timeOptions):date.toLocaleDateString(locale,dayOptions));
 return [label,(i+1)+" replies "+label+" · Message #"+(i+1)];
};
const project=(helper,dates,today,format)=>dates.map((date,i)=>{const el=stamp(i);helper.threadTime(el,date,today,format);return [el.textContent,el.parentElement.ariaLabel];});

test("Old thread summaries share only one lazy short-date formatter per draw",()=>{
 const constructions=[],Native=Intl.DateTimeFormat,nativeDate=Date.prototype.toLocaleDateString;
 const helper=make({DateTimeFormat:new Proxy(Native,{construct(target,args){constructions.push(args[1]);return Reflect.construct(target,args);}})});
 const today=now.toDateString(),recent=[now,new Date(now.getTime()+60000)],invalid=new Date(NaN);
 // Compute independent native expectations before counting the current path.
 const expectedRecent=recent.map((date,i)=>expected(date,today,i));
 const expectedOld=old.map((date,i)=>expected(date,today,i));
 const reversed=old.slice().reverse(),expectedReverse=reversed.map((date,i)=>expected(date,today,i));
 const expectedInvalid=expected(invalid,today,0);
 let calls=0;Date.prototype.toLocaleDateString=function(...args){calls++;return nativeDate.apply(this,args);};
 try{
  const first=helper.shortTimeFormatter();
  assert.deepEqual(constructions,[]);
  assert.deepEqual(project(helper,[invalid],today,first),[expectedInvalid]);
  assert.equal(calls,1);assert.deepEqual(constructions,[]);
  calls=0;
  // Real draw checks its locale/time zone key, including a today-only draw.
  first.key();assert.deepEqual(constructions,[timeOptions]);
  assert.deepEqual(project(helper,recent,today,first),expectedRecent);
  assert.deepEqual(constructions,[timeOptions]);assert.equal(calls,0);
  assert.deepEqual(project(helper,old,today,first),expectedOld);
  assert.equal(calls,0,"no per-row native short-date formatting");
  assert.deepEqual(constructions,[timeOptions,dayOptions]);
  assert.deepEqual(project(helper,reversed,today,first),expectedReverse);
  assert.deepEqual(constructions,[timeOptions,dayOptions]);
  // No persistent formatter is carried into a fresh draw.
  const second=helper.shortTimeFormatter();second.key();
  assert.deepEqual(constructions,[timeOptions,dayOptions,timeOptions]);
  assert.deepEqual(project(helper,old,today,second),expectedOld);
  assert.deepEqual(constructions,[timeOptions,dayOptions,timeOptions,dayOptions]);assert.equal(calls,0);
 }finally{Date.prototype.toLocaleDateString=nativeDate;}
});

test("Fresh draw preserves native locale, zone, exact date labels and accessibility",()=>{
 const priorZone=process.env.TZ,Native=Intl.DateTimeFormat,nativeDate=Date.prototype.toLocaleDateString;let locale="en-US";
 const helper=make({DateTimeFormat:new Proxy(Native,{construct(target,args){return Reflect.construct(target,[locale,args[1]]);}})});
 // Model a change of the browser's default locale equally for the direct
 // Date method and the new Intl formatter. No artificial parent parity red.
 Date.prototype.toLocaleDateString=function(langs,options){
  return nativeDate.call(this,Array.isArray(langs)&&!langs.length?locale:langs,options);
 };
 try{
  let prior;
  const values=[now,new Date(now.getTime()+60000),...old.slice(0,12),
    new Date(Date.UTC(2026,2,8,4,59)),new Date(Date.UTC(2026,2,8,7,1)),new Date(Date.UTC(2026,10,1,4,59)),new Date(Date.UTC(2026,10,1,6,1)),
    new Date(0),new Date(-8640000000000000),new Date(8640000000000000),new Date(NaN)];
  for(const [zone,lang] of [["UTC","en-US"],["America/New_York","de-DE"],["Asia/Kathmandu","ar-EG"],["Pacific/Auckland","ja-JP"]]){
   process.env.TZ=zone;locale=lang;
   const today=now.toDateString(),format=helper.shortTimeFormatter(),key=format.key();
   if(prior!==undefined)assert.notEqual(key,prior);
   prior=key;
   const labels=values.map((date,i)=>expected(date,today,i,Number.isFinite(date.getTime())?locale:[]));
   assert.deepEqual(project(helper,values,today,format),labels,zone+" "+locale);
  }
 }finally{
  Date.prototype.toLocaleDateString=nativeDate;
  if(priorZone==null)delete process.env.TZ;else process.env.TZ=priorZone;
 }
});

test("The actual thread display keeps one per-reader-draw formatter",()=>{
 assert.match(chat,/const today=new Date\(\).toDateString\(\),shortTime=shortTimeFormatter\(\),format=shortTime.key\(\);/);
 assert.match(chat,/threadTime\(stamp,date,day,shortTime\);/);
 assert.match(chat,/threadTime\(stamp,date,today,shortTime\);/);
 assert.match(chat,/threadLink\(excerpt,discussion.root,discussion,today,shortTime\);/);
 assert.match(chat,/threadLink\(article,original,discussion,today,shortTime\);/);
});
