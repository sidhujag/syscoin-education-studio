// Passive, detached fictional report dates. No app, data retrieval or requests.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const css=fs.readFileSync(path.resolve(__dirname,"../portal/style.css"),"utf8");
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH,args:["--no-sandbox"]});});
after(async()=>{await browser?.close();});
for(const width of [280,320,390,768])for(const scale of [1,2,3])test(`Localized report dates ${width}px ${scale}x`,async t=>{
 const p=await browser.newPage({viewport:{width,height:640},offline:true,serviceWorkers:"block"});t.after(()=>p.close());
 const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
 for(const dir of ["ltr","rtl"]){
  await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><dialog id="team-task" open><div id="team-task-work"><div class="task-page"><div class="task-report"><div class="task-reporter">Reported by Fictional Reader · <time></time></div><p class="task-report-text">Fictional reading note.</p></div></div></div></dialog></html>');
  const results=await p.evaluate(({scale})=>{
   const e=document.querySelector("time"),report=document.querySelector(".task-reporter"),reader=document.getElementById("team-task-work");
   report.style.fontSize=13*scale+"px";
   const options={month:"short",day:"numeric",year:"numeric",timeZone:"UTC"};
   const texts=["Just now","59m ago","23h ago","6d ago",...["en-US","fr-FR","de-DE","ar","he","ja-JP","ru-RU"].map(locale=>new Date(Date.UTC(2026,8,29,12)).toLocaleDateString(locale,options))];
   return texts.map(text=>{e.textContent=text;const b=reader.getBoundingClientRect(),range=new Range();range.selectNodeContents(e);const rs=[...range.getClientRects()];return {text,actual:e.textContent,fragments:rs.length,overflow:reader.scrollWidth-reader.clientWidth,contained:rs.every(r=>r.width>0&&r.height>0&&r.left>=b.left-.5&&r.right<=b.right+.5)};});
  },{scale});
  for(const r of results){assert.ok(r.fragments>0&&r.contained&&r.overflow<=1,JSON.stringify(r));assert.equal(r.actual,r.text);}
 }
 assert.deepEqual(requests,[]);
});
