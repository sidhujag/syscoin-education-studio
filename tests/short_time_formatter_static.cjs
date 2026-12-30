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
    const first=factory(),one=values.map(first),firstCount=allocations;
    const second=factory(),secondBefore=allocations,two=values.map(second),secondCount=allocations;
    return {expected,one,two,emptyCount,invalidCount,firstCount,secondBefore,secondCount};
  },{source,dates});
  assert.deepEqual(actual.one,actual.expected);assert.deepEqual(actual.two,actual.expected);
  assert.deepEqual([actual.emptyCount,actual.invalidCount,actual.firstCount,actual.secondBefore,actual.secondCount],[0,0,1,1,2]);
  assert.deepEqual(requests,[]);
});
