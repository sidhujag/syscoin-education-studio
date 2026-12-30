// Inert fictional text and URL projection. No app, source requests or activation.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const ui="data:text/javascript;base64,"+fs.readFileSync(path.join(__dirname,"../portal/ui.js")).toString("base64");
const url="https://example.invalid/lesson",other="https://example.invalid/next";
const cases=[
  ...["،","؛","؟","۔","؟»","،.)","؛؟"].map(mark=>({text:"راجع "+url+mark+" ثم تابع",links:[url]})),
  {text:"راجع "+url+"، ثم "+other+"؟",links:[url,other]},
  ...[".",";","?","。","、","！","”",")"].map(mark=>({text:"Read "+url+mark+" next",links:[url]})),
  ...["%D8%8C","%D8%9B","%D8%9F","%DB%94","،/part","؛/part","؟/part","۔/part","(part)","?q=أ،ب"].map(suffix=>({text:"Read "+url+suffix+" next",links:[url+suffix]})),
  ...["،","؛","؟","۔",".",")"].map(mark=>{
    const exact=url+"?q=ماذا"+mark;
    return {text:"راجع <"+exact+">، ثم "+other+"؟",links:[exact,other]};
  }),
  {text:"راجع <"+url+"؟ ثم تابع",links:[url]},
  {text:"See ("+url+"(part)).",links:[url+"(part)"]},
  {text:"Read abc+"+url+" then",links:[]},
  {text:"No source here.",links:[]}
];
let browser;
before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
for(const dir of ["ltr","rtl"])test("Prose links preserve exact text and terminal multilingual punctuation "+dir,async t=>{
  const page=await browser.newPage({offline:true,serviceWorkers:"block"});
  t.after(()=>page.close());
  const requests=[];await page.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  await page.setContent('<!doctype html><html dir="'+dir+'"><main></main></html>');
  const actual=await page.evaluate(async({ui,cases})=>{
    const {answerWithSources}=await import(ui);
    return cases.map(({text})=>{
      const el=answerWithSources(text);document.querySelector("main").replaceChildren(el);
      return {text:el.textContent,links:[...el.querySelectorAll("a")].map(a=>({text:a.textContent,href:a.href,target:a.target,rel:a.rel}))};
    });
  },{ui,cases});
  for(const [i,{text,links}] of cases.entries()){
    assert.deepEqual(actual[i],{text,links:links.map(link=>({text:link,href:new URL(link).href,target:"_blank",rel:"noopener noreferrer"}))},text);
  }
  assert.deepEqual(requests,[]);
});
