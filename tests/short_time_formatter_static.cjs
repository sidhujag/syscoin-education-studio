// Pure fictional timestamp formatting; no application, data, or actions.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const ui=fs.readFileSync(path.join(__dirname,"../portal/ui.js"),"utf8");
const source=ui.match(/export function shortTimeFormatter\(\)\{[\s\S]*?\n\}/)[0].replace("export ","");
const dates=[NaN,-8640000000000000,8640000000000000,0,
  ...Array.from({length:120},(_,i)=>Date.UTC(2026,2,8,3,i*4)),
  ...Array.from({length:120},(_,i)=>Date.UTC(2026,10,1,3,i*4))];
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const locale of ["en-US","ar-EG","ja-JP","de-DE","hi-IN","fa-IR"])for(const timezoneId of ["UTC","America/New_York","Asia/Kathmandu"])test("Short timestamps exact and one lazy formatter per draw "+locale+" "+timezoneId,async t=>{
  const p=await browser.newPage({locale,timezoneId,offline:true,serviceWorkers:"block"});t.after(()=>p.close());
  const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  await p.setContent("<!doctype html><main></main>");
  const actual=await p.evaluate(({source,dates})=>{
    const options={hour:"numeric",minute:"2-digit"},values=dates.map(ms=>new Date(ms)),expected=values.map(d=>d.toLocaleTimeString([],options));
    let allocations=0;
    // Count only the explicitly constructed formatter; native Date methods stay unchanged.
    const instrumented={DateTimeFormat:new Proxy(Intl.DateTimeFormat,{construct(target,args){allocations++;return Reflect.construct(target,args);}})};
    const factory=Function("Intl",source+";return shortTimeFormatter")(instrumented);
    const empty=factory(),emptyCount=allocations;empty(new Date(NaN));const invalidCount=allocations;
    const expectedKey=JSON.stringify(new Intl.DateTimeFormat([],options).resolvedOptions());
    const first=factory(),firstKey=first.key(),one=values.map(first),firstCount=allocations;
    const second=factory(),secondBefore=allocations,two=values.map(second),secondKey=second.key(),secondCount=allocations;
    const keys=[firstKey,secondKey,first.key(),second.key()],afterKeys=allocations;
    return {expected,one,two,emptyCount,invalidCount,firstCount,secondBefore,secondCount,expectedKey,keys,afterKeys};
  },{source,dates});
  assert.deepEqual(actual.one,actual.expected);assert.deepEqual(actual.two,actual.expected);
  assert.deepEqual([actual.emptyCount,actual.invalidCount,actual.firstCount,actual.secondBefore,actual.secondCount,actual.afterKeys],[0,0,1,1,2,2]);
  assert.deepEqual(actual.keys,Array(4).fill(actual.expectedKey),"Retained timestamps are keyed by the actual current locale and time zone.");
  assert.deepEqual(requests,[]);
});
// Preserve the exposed reader renderer's original four-argument contract.
// Extract only its real signature and neutral timestamp expression.
test("Short-time renderer still accepts four arguments and shared draw formatter",()=>{
  const chat=fs.readFileSync(path.join(__dirname,"../portal/chat.js"),"utf8");
  const reader=fs.readFileSync(path.join(__dirname,"../portal/worklog.js"),"utf8");
  const signature=chat.match(/function renderPost\([^\n]+\)\{/)[0];
  const stamp=chat.match(/    const time=new Date\(item.created_at\*1000\);\n    const stamp=node\([^\n]+\);/)[0];
  const maker=Function(source+";return shortTimeFormatter")();
  const render=Function("shortTimeFormatter","node","deliveryLabel","box","viewer",
    signature+"\nconst direction=item.direction;\n"+stamp+"\nreturn {stamp,allowReply,container,files};\n}\nreturn renderPost;")(
    maker,(_tag,cls,text)=>({cls,text}),()=>"","box","viewer");
  const item={created_at:1_800_000_000},container={},files={},expected=new Date(item.created_at*1000).toLocaleTimeString([],{hour:"numeric",minute:"2-digit"});
  assert.deepEqual(render(item,{},container,files),{stamp:{cls:"",text:expected},allowReply:false,container,files});
  assert.deepEqual(render(item,{},container,files,false,maker()),{stamp:{cls:"",text:expected},allowReply:false,container,files});
  assert.match(reader,/const shortTime=shortTimeFormatter\(\);\s*const rows=displayPosts/);
  assert.match(reader,/renderPost\(item,next,log,files,false,shortTime\)/);
});
